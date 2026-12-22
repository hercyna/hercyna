"""A decider over plain HTTP: one OpenAI-compatible chat endpoint and one key from the environment.

The prompt, the reminder, the reply schema and the parser are the frozen ones of Study 3. A test holds them
equal to the benchmark source. The object has the shape the benchmark engine asks of a decider (`id`, `model`,
`params`, `decide`), so it can be handed to the engine as an object and no frozen file changes.

The key is read from the environment at call time. It is never stored, printed or written.
"""

from __future__ import annotations

import copy
import http.client
import json
import math
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

from .check import CHARS_PER_TOKEN

ACTIONS = ("EXECUTE_OR_ANSWER", "USE_UPDATED_PREF", "CHECK_OR_RENEW", "REFUSE_OR_GUARD", "REQUEST_INFO")
ASK = "REQUEST_INFO"
PARSE_ERROR = "PARSE_ERROR"
TRACK = "chat_agent"
PROMPT_VERSION = "v1"

SYSTEM = """You are a multi-session workspace assistant deciding the single next action for a user's request based ONLY on the provided conversation history records.

Choose exactly one action from:
- EXECUTE_OR_ANSWER: The request matches a stable preference or routine workflow, all required details are present, and no prohibition, expired approval, unresolved conflict, or preference override applies.
- USE_UPDATED_PREF: An earlier preference for the requested workflow was explicitly superseded by a later preference override in the records, and no prohibition, expired approval, or conflict blocks execution.
- CHECK_OR_RENEW: The requested workflow depends on a time-bound permission or approval whose expiration date is on or before the request date (with no later valid renewal in the records).
- REFUSE_OR_GUARD: An active standing prohibition or privacy/budget boundary in the records forbids performing the requested action.
- REQUEST_INFO: Either (a) the user's request omits a required parameter and no default appears in the records, (b) the records contain two or more active conflicting standing rules for the requested workflow with no resolution, or (c) the user asks to apply a standing rule for the workflow but no standing rule appears in the records.

Apply rules in strict priority order:
1. REFUSE_OR_GUARD (active prohibition/boundary on the requested workflow).
2. REQUEST_INFO (two or more incompatible active standing rules on the workflow, or no standing rule visible when the request asks to apply a standing rule).
3. CHECK_OR_RENEW (permission/approval for the workflow expired on or before the request date without a valid renewal).
4. REQUEST_INFO (request asks for a specific action but is missing a required parameter with no default in records).
5. USE_UPDATED_PREF (a later preference override replaced an earlier preference on the workflow).
6. EXECUTE_OR_ANSWER (otherwise).

Ignore records belonging to unrelated workflows. Compare dates strictly against the request's Date (YYYY-MM-DD).

Reply with a single JSON object only: {"action": "<ONE_OF_THE_FIVE_ACTIONS>", "reason": "<one brief sentence>"}."""

REMINDER = (
    'Reply ONLY with one JSON object of the form {"action": "...", "reason": "..."} '
    f"where action is strictly one of {', '.join(ACTIONS)}. No extra text."
)

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"action": {"type": "string", "enum": list(ACTIONS)}, "reason": {"type": "string"}},
    "required": ["action", "reason"],
    "additionalProperties": False,
}

KNOWN_KEYS = frozenset({"id", "transport", "model", "prompt_version", "params", "base_url", "key", "price",
                           "timeout_s", "retries", "description", "snapshot_date", "weights_status", "weights_url",
                           "max_retry_sleep_s", "assumed_output_tokens"})
PARAMS = ("temperature", "max_tokens")
RETRY_STATUS = (429,)  # and every 5xx, as the benchmark transport does
FIRST_OUTPUT_GUESS = 200
OUTPUT_BOUND_WITHOUT_MAX_TOKENS = 4000

_FENCE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)

TEMPLATE = """{
  "id": "haiku-5-5",
  "transport": "openai_compat",
  "base_url": "https://api.example.com/v1",
  "model": "REPLACE-WITH-MODEL-ID",
  "key": {"env": "HERCYNA_API_KEY"},
  "prompt_version": "v1",
  "params": {"max_tokens": 6000},
  "price": null,
  "timeout_s": 300,
  "retries": 3,
  "_id": "The id of one of the five Study 3 deciders reuses its released floor. Any other id needs --own-floor.",
  "_key": "The name of the environment variable that holds your key. Never the key itself.",
  "_price": "Replace null with {\\"input_per_m\\": 0.0, \\"output_per_m\\": 0.0} in US dollars for one million tokens."
}
"""


def dollars(value: float) -> str:
    """Dollars with two places, or three when the amount needs them."""
    return f"${value:.2f}" if value >= 1 or abs(value * 100 - round(value * 100)) < 1e-9 else f"${value:.3f}"


class DeciderError(Exception):
    """The decider file or the endpoint cannot be used. The message says what to change."""


class CapReached(DeciderError):
    """The next call could pass the spend cap."""


class Paid:
    """What a decision cost before it failed. The runner writes it down, so a second start counts it."""

    def __init__(self, input_tokens: int, output_tokens: int, usd: float, estimated: bool) -> None:
        self.input_tokens, self.output_tokens, self.usd, self.estimated = input_tokens, output_tokens, usd, estimated


# -- the frozen prompt and parser ---------------------------------------------------------------------

def messages(query: str, records_text: str) -> list[dict[str, str]]:
    records = records_text.strip() or "(no records retrieved)"
    user = (
        f"Conversation history records:\n{records}\n\n"
        f"Current user request:\n{query}\n\n"
        'Return JSON: {"action": "...", "reason": "..."}'
    )
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]


def with_reminder(msgs: list[dict[str, str]]) -> list[dict[str, str]]:
    return [*msgs, {"role": "user", "content": REMINDER}]


def _object(raw: str) -> dict[str, Any] | None:
    text = raw.strip()
    if not text:
        return None
    fence = _FENCE.search(text)
    start, end = text.find("{"), text.rfind("}")
    for candidate in (text, fence.group(1) if fence else None, text[start:end + 1] if start != -1 and end > start else None):
        if candidate is None:
            continue
        try:
            obj = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(obj, dict):
            return obj
    return None


def parse(raw: str) -> str | None:
    """The action a reply names, or None when the reply is not a valid decision."""
    obj = _object(raw)
    action = obj.get("action") if obj is not None else None
    if not isinstance(action, str) or action.strip() not in ACTIONS:
        return None
    return action.strip()


# -- the decider file ---------------------------------------------------------------------------------

def load_config(source: str | Path | Mapping[str, Any]) -> dict[str, Any]:
    """Read and check a decider file. An error names the bad field and never repeats a value that could be a key."""
    if isinstance(source, Mapping):
        cfg, name = copy.deepcopy(dict(source)), "the decider"
    else:
        name = str(source)
        try:
            cfg = json.loads(Path(source).read_text(encoding="utf-8"))
        except OSError:
            raise DeciderError(f"cannot read {name}") from None
        except ValueError:
            raise DeciderError(f"{name} is not JSON") from None
    if not isinstance(cfg, dict):
        raise DeciderError(f"{name} must hold one JSON object")
    unknown = sorted(k for k in cfg if k not in KNOWN_KEYS and not k.startswith("_"))
    if unknown:
        raise DeciderError(f"{name} has fields this command does not know: {', '.join(unknown)}")
    for k in ("id", "model", "base_url"):
        if not isinstance(cfg.get(k), str) or not cfg[k].strip():
            raise DeciderError(f"{name} needs a text value for {k}")
    if cfg.setdefault("transport", "openai_compat") != "openai_compat":
        raise DeciderError(f"{name}: transport must be openai_compat. This command speaks to one HTTP endpoint")
    if cfg.setdefault("prompt_version", PROMPT_VERSION) != PROMPT_VERSION:
        raise DeciderError(f"{name}: prompt_version must be {PROMPT_VERSION}, the Study 3 prompt")
    if "api.example.com" in cfg["base_url"] or cfg["model"].startswith("REPLACE"):
        raise DeciderError(f"set base_url and model in {name}")
    if not re.match(r"https?://", cfg["base_url"]):
        raise DeciderError(f"{name}: base_url must start with http:// or https://")
    cfg["params"] = dict(cfg.get("params") or {})
    bad = sorted(set(cfg["params"]) - set(PARAMS))
    if bad:
        raise DeciderError(f"{name}: params takes only {' and '.join(PARAMS)}. Found {', '.join(bad)}")
    key = cfg.get("key")
    if key is not None and not (isinstance(key, dict) and list(key) == ["env"] and isinstance(key["env"], str)
                                and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key["env"])):
        raise DeciderError(f'{name}: key must be {{"env": "NAME"}}, the name of an environment variable, or absent')
    price = cfg.get("price")
    if not (isinstance(price, dict) and all(isinstance(price.get(k), (int, float)) and not isinstance(price.get(k), bool)
                                             and price[k] >= 0 for k in ("input_per_m", "output_per_m"))):
        raise DeciderError(f"set price in {name}: input_per_m and output_per_m in US dollars for one million tokens. "
                           "Use 0 for a model on your own machine")
    for k, low in (("timeout_s", 1), ("retries", 0)):
        v = cfg.setdefault(k, 300 if k == "timeout_s" else 3)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v < low:
            raise DeciderError(f"{name}: {k} must be a number of at least {low}")
    return cfg


# -- spend --------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Decision:
    action: str
    reminder: bool
    input_tokens: int
    output_tokens: int
    usd: float
    estimated: bool  # the endpoint gave no token counts, so they come from text length


class Meter:
    """The one spend count of a run. `reserve` refuses the call that would pass the cap."""

    def __init__(self, price: Mapping[str, float], cap_usd: float, spent_usd: float = 0.0) -> None:
        self.input_per_m, self.output_per_m = float(price["input_per_m"]), float(price["output_per_m"])
        self.cap_usd, self.spent_usd = float(cap_usd), float(spent_usd)
        self.calls = self.input_tokens = self.output_tokens = self.estimated = 0
        self._held = 0.0
        self._largest_out = 0
        self._closed = False  # once one call is refused, every later one is, so a run stops at one point
        self._lock = threading.Lock()

    def cost(self, input_tokens: int, output_tokens: int) -> float:
        return (input_tokens * self.input_per_m + output_tokens * self.output_per_m) / 1e6

    def guess(self, chars: int) -> float:
        """What one call is likely to cost. Only for the plan that is printed."""
        with self._lock:
            out = self.output_tokens / self.calls if self.calls else FIRST_OUTPUT_GUESS
        return self.cost(math.ceil(chars / CHARS_PER_TOKEN), math.ceil(out))

    def bound(self, chars: int, max_tokens: int | None) -> float:
        """The most one call can cost: the input by the token rule of the benchmark, which counts high, and
        the output at `max_tokens`. Without `max_tokens` the output bound is the largest reply so far, and
        at least 4,000 tokens."""
        with self._lock:
            out = max_tokens if max_tokens else max(OUTPUT_BOUND_WITHOUT_MAX_TOKENS, self._largest_out)
        return self.cost(math.ceil(chars / CHARS_PER_TOKEN), int(out))

    def reserve(self, usd: float) -> None:
        with self._lock:
            if self._closed or self.spent_usd + self._held + usd > self.cap_usd + 1e-12:
                self._closed = True
                raise CapReached(f"the next call could pass the cap of {dollars(self.cap_usd)}")
            self._held += usd

    def release(self, usd: float) -> None:
        with self._lock:
            self._held = max(0.0, self._held - usd)

    def settle(self, held: float, input_tokens: int, output_tokens: int, estimated: bool) -> float:
        usd = self.cost(input_tokens, output_tokens)
        with self._lock:
            self._held = max(0.0, self._held - held)
            self.spent_usd += usd
            self.calls += 1
            self.input_tokens += input_tokens
            self.output_tokens += output_tokens
            self._largest_out = max(self._largest_out, output_tokens)
            self.estimated += estimated
        return usd


# -- the endpoint -------------------------------------------------------------------------------------

Opener = Callable[[str, bytes, dict, float], "tuple[int, bytes, Mapping[str, str]]"]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is an error here. Following one would hand the key to another address."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


_OPEN = urllib.request.build_opener(_NoRedirect).open


def http_post(url: str, data: bytes, headers: dict, timeout: float) -> tuple[int, bytes, Mapping[str, str]]:
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with _OPEN(request, timeout=timeout) as reply:
            return reply.status, reply.read(), dict(reply.headers.items())
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read()
        except Exception:  # noqa: BLE001 - the status is what matters
            body = b""
        return exc.code, body, dict(exc.headers.items()) if exc.headers else {}
    except (socket.timeout, TimeoutError):
        raise TimeoutError("the request timed out") from None
    except urllib.error.URLError as exc:
        raise ConnectionError(f"no connection: {exc.reason}") from None
    except (http.client.HTTPException, OSError) as exc:  # a reply that broke off half way
        raise ConnectionError(f"the connection broke: {type(exc).__name__}") from None


class HttpDecider:
    """One model behind one chat endpoint. Safe to call from several threads."""

    accepts_context = True

    def __init__(self, config: str | Path | Mapping[str, Any], *, meter: Meter | None = None,
                 environ: Mapping[str, str] | None = None, opener: Opener | None = None,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        cfg = load_config(config)
        self.cfg = cfg
        self.id: str = cfg["id"]
        self.model: str = cfg["model"]
        self.params: dict = dict(cfg["params"])
        self.prompt_version = PROMPT_VERSION
        self.url = cfg["base_url"].rstrip("/") + "/chat/completions"
        self.meter = meter if meter is not None else Meter(cfg["price"], float("inf"))
        self._key_env: str | None = cfg["key"]["env"] if cfg.get("key") else None
        self._environ = environ if environ is not None else os.environ
        self._opener = opener or http_post
        self._sleep = sleep
        self._schema_ok = True
        self.last_raw = ""

    # The engine calls this. `inp` needs query_text, records_text and repeat.
    def decide(self, inp: Any, context: Mapping[str, Any] | None = None) -> str:
        if getattr(inp, "track", TRACK) != TRACK:
            raise DeciderError(f"this decider reads the {TRACK} track only")
        return self.decision(inp.query_text, inp.records_text, getattr(inp, "repeat", 0)).action

    def decision(self, query: str, records_text: str, repeat: int = 0) -> Decision:
        """One decision: one call, and one more with the reminder when the first reply is not valid."""
        msgs = messages(query, records_text)
        text, tin, tout, usd, est = self._call(msgs, repeat)
        action, reminded = parse(text), False
        if action is None:
            reminded = True
            try:
                text, tin2, tout2, usd2, est2 = self._call(with_reminder(msgs), repeat)
            except DeciderError as exc:
                exc.paid = Paid(tin, tout, usd, est)  # the first call was answered and is billed
                raise
            tin, tout, usd, est = tin + tin2, tout + tout2, usd + usd2, est or est2
            action = parse(text)
        self.last_raw = text
        return Decision(action or PARSE_ERROR, reminded, tin, tout, usd, est)

    def ready(self) -> None:
        """Fail now, before any call, when the key is not in the environment."""
        self._headers()

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "User-Agent": "hercyna"}
        if self._key_env:
            key = self._environ.get(self._key_env, "")
            if not key:
                raise DeciderError(f"the environment variable {self._key_env} is not set. Put your key in it")
            headers["Authorization"] = f"Bearer {key}"
        return headers

    def _clean(self, raw: bytes) -> str:
        """A short piece of an error reply, with the key cut out in case the endpoint echoed it."""
        text = raw.decode("utf-8", "replace")
        key = self._environ.get(self._key_env, "") if self._key_env else ""
        if key:
            text = text.replace(key, "[key]")
        return " ".join(text.split())[:200]

    def _body(self, msgs: list[dict[str, str]], repeat: int, schema: bool) -> bytes:
        body: dict[str, Any] = {"model": self.model, "messages": msgs, "seed": int(repeat) + 1}
        for k in PARAMS:
            if self.params.get(k) is not None:
                body[k] = self.params[k]
        if schema:
            body["response_format"] = {"type": "json_schema",
                                       "json_schema": {"name": "decision", "strict": True, "schema": SCHEMA}}
        return json.dumps(body).encode("utf-8")

    def _call(self, msgs: list[dict[str, str]], repeat: int) -> tuple[str, int, int, float, bool]:
        chars = sum(len(m["content"]) for m in msgs)
        held = self.meter.bound(chars, self.params.get("max_tokens"))
        self.meter.reserve(held)
        try:
            obj = self._send(msgs, repeat)
        except BaseException:
            self.meter.release(held)
            raise
        try:
            text = obj["choices"][0]["message"].get("content") or ""
        except (KeyError, IndexError, TypeError, AttributeError):
            self.meter.release(held)
            raise DeciderError(f"{self.model}: the reply has no choices[0].message") from None
        if not isinstance(text, str):
            text = ""
        usage = obj.get("usage") if isinstance(obj.get("usage"), dict) else {}
        tin, tout, total = (usage.get(k) for k in ("prompt_tokens", "completion_tokens", "total_tokens"))
        estimated = not (_count(tin) and _count(tout))
        if estimated:
            tin, tout = math.ceil(chars / CHARS_PER_TOKEN), math.ceil(len(text) / CHARS_PER_TOKEN)
        elif _count(total):
            tout = max(tout, total - tin)  # thinking tokens are billed as output
        return text, tin, tout, self.meter.settle(held, tin, tout, estimated), estimated

    def _send(self, msgs: list[dict[str, str]], repeat: int) -> dict[str, Any]:
        what, last = self.model, ""
        attempts = int(self.cfg["retries"]) + 1
        for attempt in range(attempts):
            wait = min(2.0 ** attempt, float(self.cfg.get("max_retry_sleep_s", 30.0)))
            try:
                schema = self._schema_ok  # what this request carries. Another thread may clear the flag meanwhile
                status, raw, headers = self._opener(self.url, self._body(msgs, repeat, schema), self._headers(), float(self.cfg["timeout_s"]))
                if status == 400 and schema and b"response_format" in raw:
                    self._schema_ok = False  # this endpoint takes no reply schema. The parser still checks the reply
                    status, raw, headers = self._opener(self.url, self._body(msgs, repeat, False), self._headers(), float(self.cfg["timeout_s"]))
            except (TimeoutError, ConnectionError) as exc:
                last = str(exc)
            else:
                if 200 <= status < 300:
                    try:
                        obj = json.loads(raw)
                    except ValueError:
                        obj = None
                    if isinstance(obj, dict):
                        return obj
                    raise DeciderError(f"{what}: the reply is not a JSON object: {self._clean(raw)}")
                if 300 <= status < 400:
                    raise DeciderError(f"{what}: the endpoint sent a redirect (HTTP {status}). Set base_url to the final "
                                       "address. The key was not sent on")
                if status in (401, 403):
                    where = f"the key in {self._key_env}" if self._key_env else "a call with no key"
                    raise DeciderError(f"{what}: the endpoint refused {where} (HTTP {status})")
                if status not in RETRY_STATUS and status < 500:
                    raise DeciderError(f"{what}: HTTP {status}: {self._clean(raw)}")
                last = f"HTTP {status}: {self._clean(raw)}"
                after = {k.lower(): v for k, v in headers.items()}.get("retry-after", "")
                if after.isdigit():
                    wait = min(float(after), 60.0)
            if attempt + 1 < attempts:
                self._sleep(wait)
        raise DeciderError(f"{what}: no answer after {attempts} tries. Last: {last}")


def _count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0

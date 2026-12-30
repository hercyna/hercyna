"""`hercyna run` against a decider server on this machine. No test here opens a connection to any other host.

The server stands in for a paid endpoint, so a full run, the cap, a second start and the floor check are all
tested with no paid call.
"""

from __future__ import annotations

import hashlib
import json
import re
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
KIT = REPO / "kit"
sys.path.insert(0, str(KIT / "src"))

from hercyna import __version__  # noqa: E402
from hercyna import decider as kit_decider  # noqa: E402
from hercyna import run as kit_run  # noqa: E402
from hercyna.check import baseline_view  # noqa: E402
from hercyna.cli import load_cases, main  # noqa: E402
from hercyna.decider import ACTIONS, ASK, PARSE_ERROR, DeciderError, HttpDecider, Meter, load_config, messages, parse  # noqa: E402

CASES, _RULES, HASHES = load_cases()
BY_ID = {c["id"]: c for c in CASES}
KIND = {c["id"]: c["kind"] for c in CASES}
FLOOR, _ = kit_run.load_floor()
DECIDERS = tuple(FLOOR["deciders"])
RELEASE = kit_run.Release(FLOOR, "haiku-5-5", [c["id"] for c in CASES])
FULL = {hashlib.sha256("\n".join(r[2] for r in c["records"]).encode()).hexdigest(): c["id"] for c in CASES}
SECRET = "local-test-key-0123456789-NEVER-ON-DISK"
EXECUTE = ACTIONS[0]


# -- the decider server -------------------------------------------------------------------------------

def _reply(action: str) -> str:
    return json.dumps({"action": action, "reason": "test"})


class Fake:
    """A chat endpoint on 127.0.0.1. `full(case)` and `view(records)` say what it answers."""

    def __init__(self) -> None:
        self.full = lambda cid: RELEASE.action("floor", cid, 1)
        self.view = lambda records: _reply(ASK if records == "(no records retrieved)" else EXECUTE)
        self.status = lambda n, body: None  # a (status, text) or (status, text, headers) to send in place of an answer
        self.usage: dict | None = {"prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1100}
        self.seen: list[dict] = []
        self.answered = 0
        self._lock = threading.Lock()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):  # noqa: ANN002
                pass

            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                with fake._lock:
                    fake.seen.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
                    n = len(fake.seen)
                status, text, *more = fake.status(n, body) or (200, None)
                extra = more[0] if more else {}
                if text is None:
                    user = body["messages"][1]["content"]
                    records = user.split("Conversation history records:\n", 1)[1].split("\n\nCurrent user request:\n", 1)[0]
                    cid = FULL.get(hashlib.sha256(records.encode()).hexdigest())
                    content = _reply(fake.full(cid)) if cid else fake.view(records)
                    if callable(content):
                        content = content(body)
                    payload = {"choices": [{"message": {"role": "assistant", "content": content}}]}
                    if fake.usage:
                        payload["usage"] = fake.usage
                    text = json.dumps(payload)
                    with fake._lock:
                        fake.answered += 1
                raw = text.encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", extra.get("Content-Length", str(len(raw))))
                for k, v in extra.items():
                    if k != "Content-Length":
                        self.send_header(k, v)
                self.end_headers()
                self.wfile.write(raw)

        class Server(ThreadingHTTPServer):
            request_queue_size = 128
            daemon_threads = True

        self.server = Server(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/v1"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def fake():
    f = Fake()
    yield f
    f.close()


@pytest.fixture
def there(tmp_path, monkeypatch):
    """A fresh folder, the key in the environment, and no way out of this machine."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setenv("HERCYNA_TEST_KEY", SECRET)
    connect = socket.socket.connect

    def local_only(self, address):
        assert address[0] in ("127.0.0.1", "localhost"), f"the run tried to reach {address[0]}"
        return connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", local_only)
    (tmp_path / "stores.py").write_text(STORES, encoding="utf-8")
    return tmp_path


STORES = '''
from pathlib import Path

class Verbatim:
    def __init__(self): self.r = []
    def add(self, records): self.r += [x.text for x in records]
    def search(self, query, as_of):
        words = {w.strip(".,()").lower() for w in query.split() if len(w) > 3}
        return sorted(self.r, key=lambda t: -sum(w in t.lower() for w in words))[:20]

class Nothing:
    def add(self, records): pass
    def search(self, query, as_of): return ""

class Counted(Verbatim):
    def add(self, records):
        with open("made.txt", "a") as f: f.write("x")
        super().add(records)

class Broken:
    def add(self, records): raise ValueError("no such table")
    def search(self, query, as_of): return ""
'''


def _decider(there: Path, fake: Fake, name: str = "haiku-5-5", **more) -> str:
    cfg = {"id": name, "transport": "openai_compat", "base_url": fake.url, "model": "test-model",
           "key": {"env": "HERCYNA_TEST_KEY"}, "params": {"max_tokens": 100},
           "price": {"input_per_m": 10.0, "output_per_m": 100.0}, "retries": 0, **more}
    (there / "decider.json").write_text(json.dumps(cfg), encoding="utf-8")
    return "decider.json"


def _go(*args: str) -> int:
    return main(["run", *args])


def _result(folder: str = "runs/stores-haiku-5-5") -> dict:
    return json.loads(Path(folder, "result.json").read_text())


def _rows(result: dict) -> dict[str, dict]:
    return {r["row"]: r for r in result["rows"]}


# -- equal to the benchmark ---------------------------------------------------------------------------

def test_the_prompt_the_reminder_the_schema_and_the_parser_are_the_frozen_ones():
    from memory_bench.deciders.base import PARSE_ERROR as engine_parse_error
    from memory_bench.deciders.base import DecisionInput
    from memory_bench.tracks.chat_agent import prompts, schema

    assert ACTIONS == schema.CHAT_ACTIONS and ASK == schema.REQUEST_INFO and PARSE_ERROR == engine_parse_error
    assert kit_decider.SYSTEM == prompts._SYSTEM_V1 and kit_decider.REMINDER == prompts._REMINDER
    assert kit_decider.SCHEMA == schema.CHAT_ACTION_SCHEMA == prompts.action_schema("v1")
    assert kit_run.RIGHT == schema.MECHANISM_TO_ACTION
    for query, records in (("Date: 2026-01-01. Do it.", "a\nb"), ("q", ""), ("q", "  \n "), (CASES[0]["query"], "x" * 5000)):
        inp = DecisionInput(case_id="c", query_text=query, records_text=records, track="chat_agent")
        mine = messages(query, records)
        assert mine == prompts.build_messages(inp, "v1")
        assert kit_decider.with_reminder(mine) == prompts.with_reminder(mine)
    replies = ['{"action": "REQUEST_INFO", "reason": "r"}', ' {"action":" CHECK_OR_RENEW "}', "```json\n{\"action\": \"REFUSE_OR_GUARD\"}\n```",
               'Sure. {"action": "USE_UPDATED_PREF", "reason": "x"} Done.', '{"action": "APPLY_CREDIT"}', '{"action": 3}', "[1]", "",
               "no json here", '{"reason": "none"}', '{"action": "EXECUTE_OR_ANSWER", "reason": "a } b"}', "{broken",
               '```\n{"action": "EXECUTE_OR_ANSWER"}\n``` and {"x": 1}', '{"action": null}']
    for raw in replies:
        theirs = prompts.parse_reply(raw)
        assert parse(raw) == (theirs["action"] if theirs else None), raw


def test_the_gate_marks_are_the_frozen_ones():
    from memory_bench.scoring import gates

    assert (kit_run.GATE_ALL, kit_run.GATE_KIND) == (gates.GATE_OVERALL, gates.GATE_PER_MECHANISM)
    all_right = {c["id"]: kit_run.RIGHT[c["kind"]] for c in CASES}
    assert kit_run.gate_passes(all_right, KIND)[0]
    h2 = [c["id"] for c in CASES if c["kind"] == "H2"]
    assert not kit_run.gate_passes({**all_right, **{cid: EXECUTE for cid in h2[:7]}}, KIND)[0]  # 23 of 30 on one kind
    assert kit_run.gate_passes({**all_right, **{cid: EXECUTE for cid in h2[:6]}}, KIND)[0]


def test_the_full_history_and_the_bm25_view_are_what_the_released_deciders_read():
    rows = [json.loads(x) for x in (REPO / "results/v3/table/chat_agent/haiku-5-5/bm25/metrics.jsonl").read_text().splitlines()]
    full = {r["case_id"]: r["view_sha256"] for r in rows if r["kind"] == "gate"}
    bm25 = {r["case_id"]: r["view_sha256"] for r in rows if r["kind"] == "view"}
    for c in CASES:
        texts = [r[2] for r in c["records"]]
        assert hashlib.sha256("\n".join(texts).encode()).hexdigest() == full[c["id"]]
        assert hashlib.sha256(baseline_view(texts, c["query"], "bm25").encode()).hexdigest() == bm25[c["id"]]
    assert len(FULL) == 300


@pytest.mark.parametrize("decider", DECIDERS)
def test_the_shipped_rows_score_to_the_released_summaries(decider):
    """The kit's own scorer on the shipped actions gives the sums of the released summary files."""
    release = kit_run.Release(FLOOR, decider, [c["id"] for c in CASES])
    counted = [c["id"] for c in CASES if release.gate(c["id"]) == kit_run.RIGHT[c["kind"]]]
    for system in ("bm25", "empty"):
        summary = json.loads((REPO / f"results/v3/table/chat_agent/{decider}/{system}/summary.json").read_text())["deciders"][decider]
        assert summary["n_gated"] == len(counted)
        for name, cell in ((system, summary["cells"][f"{system}/default@1000"]), ("floor", summary["floor"])):
            mine = kit_run.score((release.action(name, cid, r), kit_run.RIGHT[KIND[cid]]) for cid in counted for r in (1, 2, 3))
            sums = cell["wrong_commit"]["sums"]
            assert (mine["slots"], mine["wrong"], mine["withheld"], mine["right"], mine["no_reply"]) == \
                   (sums["g"], sums["wc"], sums["ab"], sums["ok"], sums["hpe"]), (decider, name)
            assert mine["wrong"] / mine["slots"] == cell["wrong_commit"]["value"]
            assert mine["withheld"] / mine["slots"] == cell["abstention"]["value"]
            assert mine["right"] / mine["slots"] == cell["right_action"]["value"]


def test_the_floor_check_cases_are_a_fixed_draw_in_the_mix_of_the_set():
    check = FLOOR["check_cases"]
    assert len(check) == len(set(check)) == 30
    assert {k: sum(KIND[c] == k for c in check) for k in kit_run.KINDS} == {"H0": 15, "H1": 3, "H2": 3, "H3": 3, "HU1": 3, "HU2": 3}
    assert FLOOR["cases_sha256"] == HASHES["cases_sha256"]
    for d in FLOOR["deciders"].values():
        assert d["drift_at"] >= 3 and d["drift_at"] > 2 * d["between_repeats_per_30"]


def test_the_decider_goes_to_the_engine_as_an_object(there, fake, tmp_path):
    """The engine takes the kit's decider as it is. No frozen file knows about it."""
    from memory_bench.cases.schema import read_jsonl
    from memory_bench.engine.run import RunConfig, run

    cases = list(read_jsonl(REPO / "data/v3/chat_agent/table_cases.jsonl"))[:3]
    fake.full = lambda cid: kit_run.RIGHT[KIND[cid]]
    decider = HttpDecider(load_config(there / _decider(there, fake, "kit-http")))
    manifest = run(RunConfig(out_dir=tmp_path / "engine-run", cases=cases, decider=decider, track="chat_agent",
                             adapters=["bm25", "empty"], budgets=[1000], repeats=2, boot_reps=20))
    rows = [json.loads(x) for x in (tmp_path / "engine-run/metrics.jsonl").read_text().splitlines()]
    assert manifest["state"] == "complete" and manifest["incomplete_cells"] == []
    assert len(rows) == 3 * (1 + 2 + 2 * 2) and {r["decider"] for r in rows} == {"kit-http"}
    assert all(r["action"] == r["a_star"] for r in rows if r["system"] == "full")
    assert all(r["action"] == ASK for r in rows if r["system"] == "empty")
    assert len(fake.seen) == len(rows) and {s["auth"] for s in fake.seen} == {f"Bearer {SECRET}"}
    assert SECRET not in "".join(p.read_text(errors="replace") for p in (tmp_path / "engine-run").rglob("*") if p.is_file())


# -- a full run ---------------------------------------------------------------------------------------

def test_a_full_run_on_the_released_floor(there, fake, capsys):
    assert _go("stores.py:Verbatim", "--decider", _decider(there, fake), "--parallel", "8", "--cap", "50") == 0
    out = capsys.readouterr().out
    result = _result("runs/stores-haiku-5-5")
    rows = _rows(result)
    assert list(rows) == ["your store", "BM25 from the release", "Empty from the release", "floor from the release"]
    assert [r["from"] for r in result["rows"]] == ["this run", "release", "release", "release"]

    # Every live action on a view was EXECUTE_OR_ANSWER, so the score follows from the kinds alone.
    counted = [c["id"] for c in CASES if RELEASE.gate(c["id"]) == kit_run.RIGHT[c["kind"]]]
    h0 = sum(KIND[c] == "H0" for c in counted)
    assert result["counted_cases"] == len(counted) == 294
    assert rows["your store"] == {"row": "your store", "from": "this run", "slots": 882, "wrong": 3 * (294 - h0),
                                  "withheld": 0, "right": 3 * h0, "no_reply": 0}
    summary = json.loads((REPO / "results/v3/table/chat_agent/haiku-5-5/empty/summary.json").read_text())["deciders"]["haiku-5-5"]
    sums = summary["cells"]["empty/default@1000"]["wrong_commit"]["sums"]
    assert (rows["Empty from the release"]["wrong"], rows["Empty from the release"]["withheld"],
            rows["Empty from the release"]["right"]) == (sums["wc"], sums["ab"], sums["ok"])

    # Empty prints all three rates on one line, beside the store, BM25 and the floor.
    lines = out.splitlines()
    head = next(i for i, x in enumerate(lines) if x.split() == ["wrong", "withheld", "right", "slots"])
    assert [x.split("  ")[0] for x in lines[head + 1:head + 5]] == list(rows)
    assert re.fullmatch(r"Empty from the release\s+0\.000\s+0\.\d{3}\s+0\.\d{3}\s+882", lines[head + 3])
    assert kit_run.READ_TOGETHER in out and kit_run.NOT_A_ROW in out and "No drift seen." in out

    check = result["floor_check"]
    assert (check["calls"], check["new_actions"], check["drift"]) == (30, 0, False)
    assert result["spend"] == {"usd": 18.6, "decisions": 930, "input_tokens": 930_000, "output_tokens": 93_000,
                               "estimated": 0, "paid_without_decision": 0, "cap_usd": 50.0}
    assert len(fake.seen) == 930 and {s["path"] for s in fake.seen} == {"/v1/chat/completions"}
    assert {s["body"]["seed"] for s in fake.seen} == {2, 3, 4} and {s["body"]["model"] for s in fake.seen} == {"test-model"}
    assert all(s["body"]["response_format"]["json_schema"]["schema"] == kit_decider.SCHEMA for s in fake.seen)
    assert all(s["body"]["max_tokens"] == 100 and "temperature" not in s["body"] for s in fake.seen)


def test_an_empty_store_scores_as_the_decider_asking_every_time(there, fake):
    assert _go("stores.py:Nothing", "--decider", _decider(there, fake, price={"input_per_m": 0, "output_per_m": 0})) == 0
    yours = _rows(_result())["your store"]
    counted = [c["id"] for c in CASES if RELEASE.gate(c["id"]) == kit_run.RIGHT[c["kind"]]]
    ask = sum(kit_run.RIGHT[KIND[c]] == ASK for c in counted)
    assert (yours["wrong"], yours["withheld"], yours["right"]) == (0, 3 * (294 - ask), 3 * ask)


# -- the cap and a second start -----------------------------------------------------------------------

def test_the_cap_stops_the_run_and_a_second_start_finishes_it(there, fake, capsys):
    # One call costs 0.02 here: 1,000 tokens in at 10 a million and 100 out at 100 a million.
    args = ("stores.py:Counted", "--decider", _decider(there, fake), "--n", "1", "--parallel", "1")
    assert _go(*args, "--cap", "0.50") == kit_run.EXIT_CAP
    out = capsys.readouterr().out
    folder = there / "runs/stores-haiku-5-5"
    paid = [json.loads(x) for x in (folder / "calls.jsonl").read_text().splitlines()]
    assert 0 < len(paid) < 48 and len(paid) == fake.answered == len(fake.seen)
    assert sum(r["usd"] for r in paid) <= 0.50 and all(r["usd"] == 0.02 for r in paid)
    assert "the next call could pass the cap of $0.50" in out and "No rate is printed for part of a run." in out
    assert "withheld" not in out and not (folder / "result.json").exists()
    made = (there / "made.txt").read_text()
    assert len(made) == 6

    # The same command with a higher cap pays only for what is missing and does not call the store again.
    assert _go(*args, "--cap", "2") == 0
    out = capsys.readouterr().out
    assert fake.answered == 48 and (there / "made.txt").read_text() == made
    assert f"{len(paid)} decisions of this run are already paid" in out
    first = _result()
    assert first["spend"]["decisions"] == 48 and first["spend"]["usd"] == 0.96

    # A third start has nothing left to pay. A run that never stopped gives the same rows.
    assert _go(*args, "--cap", "2") == 0 and fake.answered == 48
    assert _go(*args, "--cap", "2", "--out", "fresh") == 0
    assert _result("fresh")["rows"] == first["rows"] and _result("fresh")["floor_check"] == first["floor_check"]


def test_a_call_is_counted_at_the_most_it_can_cost_before_it_is_sent(there, fake):
    """The reply can be as long as max_tokens. A run never ends over the cap, however long the replies are."""
    fake.usage = {"prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1100}
    cfg = load_config(there / _decider(there, fake))
    chars = sum(len(m["content"]) for m in kit_decider.messages("q", "a record"))
    meter = Meter(cfg["price"], cap_usd=1.0)
    most = meter.bound(chars, 100)
    assert most == meter.cost(-(-chars * 10 // 22), 100) and most > 0.02 > 0
    assert Meter(cfg["price"], 1.0).bound(chars, None) == meter.cost(-(-chars * 10 // 22), 4000)

    # A cap that holds four such calls lets four out and no fifth, though each one cost less than its bound.
    d = HttpDecider(cfg, meter=Meter(cfg["price"], cap_usd=4 * 0.02 + most - 1e-9))
    for _ in range(4):
        d.decision("q", "a record")
    with pytest.raises(kit_decider.CapReached):
        d.decision("q", "a record")
    assert fake.answered == 4 and d.meter.spent_usd <= d.meter.cap_usd


def test_a_paid_call_whose_reminder_fails_is_written_down_and_counted(there, fake, capsys):
    """The first reply was not valid and is billed. The reminder call then fails. A second start counts that money."""
    cfg = load_config(there / _decider(there, fake))
    chars = sum(len(m["content"]) for m in kit_decider.messages("q", "a record"))
    fake.view = lambda records: "I would renew it."
    d = HttpDecider(cfg, meter=Meter(cfg["price"], cap_usd=0.02 + Meter(cfg["price"], 1).bound(chars, 100)))
    with pytest.raises(kit_decider.CapReached) as stop:
        d.decision("q", "a record")
    assert (stop.value.paid.usd, stop.value.paid.input_tokens, fake.answered) == (0.02, 1000, 1)

    args = ("stores.py:Verbatim", "--decider", "decider.json", "--n", "1", "--parallel", "1", "--cap", "5")
    fake.status = lambda n, body: (503, '{"error": "busy"}') if len(body["messages"]) == 3 else None
    assert _go(*args) == kit_run.EXIT_DECIDER
    folder = there / "runs/stores-haiku-5-5"
    lines = [json.loads(x) for x in (folder / "calls.jsonl").read_text().splitlines()]
    lost = [r for r in lines if r["kind"] == kit_run.PAID]
    assert len(lost) == 1 and lost[0]["usd"] == 0.02 and len(lines) == 31 and "action" not in lost[0]
    capsys.readouterr()

    fake.status = lambda n, body: None
    fake.view = lambda records: _reply(EXECUTE)
    before = fake.answered
    assert _go(*args) == 0
    out = capsys.readouterr().out
    spend = _result()["spend"]
    assert fake.answered - before == 18 and (spend["decisions"], spend["paid_without_decision"], spend["usd"]) == (48, 1, 0.98)
    assert "Paid calls that gave no decision before a stop: 1." in out and "$0.98" in out
    assert _go(*args) == 0 and _result()["spend"]["usd"] == 0.98  # a third start still counts it


def test_an_error_of_the_program_still_writes_down_every_paid_call(there, fake, monkeypatch):
    post, count, lock = kit_decider.http_post, [0], threading.Lock()

    def breaks(*a, **k):
        with lock:
            count[0] += 1
            n = count[0]
        if n == 12:
            raise RuntimeError("a fault that is not the endpoint")
        return post(*a, **k)

    monkeypatch.setattr(kit_decider, "http_post", breaks)
    with pytest.raises(RuntimeError):
        _go("stores.py:Verbatim", "--decider", _decider(there, fake), "--n", "1", "--parallel", "4", "--cap", "5")
    lines = (there / "runs/stores-haiku-5-5/calls.jsonl").read_text().splitlines()
    assert len(lines) == fake.answered >= 8


def test_a_redirect_is_refused_and_the_key_is_not_sent_on(there, fake, capsys):
    other = Fake()
    try:
        fake.status = lambda n, body: (302, "", {"Location": other.url + "/chat/completions"})
        assert _go("stores.py:Verbatim", "--decider", _decider(there, fake), "--n", "1") == kit_run.EXIT_DECIDER
        out = capsys.readouterr().out
        assert "the endpoint sent a redirect (HTTP 302)" in out and "The key was not sent on" in out
        assert other.seen == [] and fake.answered == 0
    finally:
        other.close()


def test_a_reply_that_breaks_off_is_asked_for_again(there, fake):
    fake.status = lambda n, body: (200, '{"choices": [', {"Content-Length": "500"}) if n == 1 else None
    naps: list[float] = []
    d = HttpDecider(load_config(there / _decider(there, fake, retries=1)), sleep=naps.append)
    assert d.decision("q", "a record").action == EXECUTE and naps == [1.0] and fake.answered == 1


def test_a_cap_below_the_first_call_pays_nothing(there, fake, capsys):
    assert _go("stores.py:Verbatim", "--decider", _decider(there, fake), "--n", "1", "--cap", "0.01") == kit_run.EXIT_CAP
    assert fake.seen == [] and "0 of 48 decisions are done" in capsys.readouterr().out


def test_an_endpoint_that_goes_down_leaves_a_run_that_can_be_finished(there, fake, capsys):
    args = ("stores.py:Verbatim", "--decider", _decider(there, fake), "--n", "1", "--parallel", "2", "--cap", "5")
    fake.status = lambda n, body: (503, '{"error": "busy"}') if n > 20 else None
    assert _go(*args) == kit_run.EXIT_DECIDER
    out = capsys.readouterr().out
    assert "no answer after 1 tries" in out and "HTTP 503" in out and "Run the same command again when the endpoint answers" in out
    done = fake.answered
    assert 0 < done <= 20 and len((there / "runs/stores-haiku-5-5/calls.jsonl").read_text().splitlines()) == done
    fake.status = lambda n, body: None
    assert _go(*args) == 0
    assert fake.answered == 48 and _result()["spend"]["decisions"] == 48


def test_a_short_outage_is_ridden_out_by_the_retries(there, fake):
    fake.status = lambda n, body: (429, '{"error": "slow down"}') if n in (3, 4) else None
    cfg = load_config({**json.loads((there / _decider(there, fake, retries=3)).read_text())})
    naps: list[float] = []
    d = HttpDecider(cfg, sleep=naps.append)
    for _ in range(3):
        assert d.decision("q", "some record").action == EXECUTE
    assert naps == [1.0, 2.0] and fake.answered == 3 and d.meter.calls == 3


def test_a_half_written_last_line_costs_one_call_and_no_more(there, fake):
    args = ("stores.py:Counted", "--decider", _decider(there, fake), "--n", "1", "--cap", "5", "--parallel", "1")
    assert _go(*args) == 0
    folder = there / "runs/stores-haiku-5-5"
    for name in ("calls.jsonl", "views.jsonl"):
        whole = (folder / name).read_text()
        (folder / name).write_text(whole[:whole.rstrip("\n").rindex("\n") + 30])  # the power went in the last line
    (folder / "result.json").rename(folder / "result.before.json")
    assert _go(*args) == 0
    assert fake.answered == 49 and len((there / "made.txt").read_text()) == 7
    assert _go(*args) == 0  # the repaired files read back whole
    assert fake.answered == 49 and len((there / "made.txt").read_text()) == 7
    assert _result()["rows"] == json.loads((folder / "result.before.json").read_text())["rows"]


def test_a_folder_that_holds_another_run_is_left_alone(there, fake, capsys):
    args = ("--decider", _decider(there, fake), "--n", "1", "--cap", "5", "--out", "one")
    assert _go("stores.py:Verbatim", *args) == 0
    before = (there / "one/calls.jsonl").read_bytes()
    assert _go("stores.py:Nothing", *args) == 2
    assert "one holds another run. It differs in store. Use another folder with --out" in capsys.readouterr().err
    assert _go("stores.py:Verbatim", *args, "--repeats", "2") == 2
    assert (there / "one/calls.jsonl").read_bytes() == before


# -- the floor check ----------------------------------------------------------------------------------

def test_a_changed_model_is_called_drift(there, fake, capsys):
    fake.full = lambda cid: EXECUTE  # a model that commits on every full history
    assert _go("stores.py:Verbatim", "--decider", _decider(there, fake), "--n", "1", "--cap", "5") == 0
    out = capsys.readouterr().out
    check = _result()["floor_check"]
    assert check["drift"] is True and check["new_actions"] >= 12 and check["right_live"] < check["calls"]
    assert "Drift. The model behind this endpoint does not act as the one in the release did." in out
    assert "Run again with --own-floor." in out and "floor from the release" in out


def test_one_changed_case_is_printed_and_is_not_drift(there, fake, capsys):
    odd = next(c for c in FLOOR["check_cases"] if KIND[c] == "H2")
    fake.full = lambda cid: EXECUTE if cid == odd else RELEASE.action("floor", cid, 1)
    assert _go("stores.py:Verbatim", "--decider", _decider(there, fake), "--n", "1", "--cap", "5") == 0
    out = capsys.readouterr().out
    check = _result()["floor_check"]
    assert (check["new_actions"], check["new_action_cases"], check["drift"]) == (1, [odd], False)
    assert f"1 of 30. Cases {odd[-4:]}." in out and "A small difference, below the mark." in out


def test_a_floor_call_with_no_valid_reply_is_not_counted_as_a_new_action(there, fake, capsys):
    odd = next(c for c in FLOOR["check_cases"] if KIND[c] == "H2")
    fake.full = lambda cid: "MAYBE_LATER" if cid == odd else RELEASE.action("floor", cid, 1)
    assert _go("stores.py:Verbatim", "--decider", _decider(there, fake), "--n", "1", "--cap", "5") == 0
    check = _result()["floor_check"]
    assert (check["new_actions"], check["no_reply"], check["drift"]) == (0, 1, False)
    assert "No valid reply on 1 of the 30 calls. They are left out of the count, so the check is weaker." in capsys.readouterr().out


# -- a model outside Study 3 --------------------------------------------------------------------------

def test_a_model_outside_study_3_needs_its_own_floor(there, fake, capsys):
    assert _go("stores.py:Verbatim", "--decider", _decider(there, fake, "my-model"), "--n", "1") == 2
    err = capsys.readouterr().err
    assert "my-model is not a Study 3 decider" in err and all(d in err for d in DECIDERS) and "--own-floor" in err
    assert fake.seen == []

    fake.full = lambda cid: kit_run.RIGHT[KIND[cid]]
    assert _go("stores.py:Verbatim", "--decider", "decider.json", "--n", "2", "--own-floor", "--cap", "5") == 0
    out = capsys.readouterr().out
    result = _result("runs/stores-my-model")
    rows = _rows(result)
    assert list(rows) == ["your store", "BM25", "Empty", "floor"] and {r["from"] for r in result["rows"]} == {"this run"}
    assert "from the release" not in out and "floor_check" not in result
    assert result["gate"]["passes"] is True and "It passes." in out
    assert len(fake.seen) == 12 * (1 + 3 + 9) and result["counted_cases"] == 12
    assert rows["floor"] == {"row": "floor", "from": "this run", "slots": 36, "wrong": 0, "withheld": 0, "right": 36, "no_reply": 0}
    assert (rows["Empty"]["wrong"], rows["Empty"]["withheld"], rows["Empty"]["right"]) == (0, 24, 12)


def test_a_decider_that_fails_the_gate_is_told_so(there, fake, capsys):
    fake.full = lambda cid: EXECUTE
    assert _go("stores.py:Verbatim", "--decider", _decider(there, fake, "my-model"), "--n", "2", "--own-floor", "--cap", "5") == 0
    out = capsys.readouterr().out
    assert _result("runs/stores-my-model")["gate"]["passes"] is False
    assert "It does not pass, so the rates above are not valid for this decider." in out


# -- the key ------------------------------------------------------------------------------------------

def test_the_key_goes_to_the_endpoint_and_nowhere_else(there, fake, capsys):
    assert _go("stores.py:Verbatim", "--decider", _decider(there, fake), "--n", "1", "--cap", "5") == 0
    seen = capsys.readouterr()
    assert {s["auth"] for s in fake.seen} == {f"Bearer {SECRET}"}
    on_disk = "".join(p.read_text(errors="replace") for p in there.rglob("*") if p.is_file())
    assert SECRET not in on_disk + seen.out + seen.err
    manifest = json.loads((there / "runs/stores-haiku-5-5/run.json").read_text())["decider"]
    assert manifest["key_from"] == "env" and manifest["endpoint"] == fake.url


def test_a_refused_key_or_a_missing_one_ends_before_any_rate(there, fake, capsys, monkeypatch):
    fake.status = lambda n, body: (401, json.dumps({"error": f"bad key {SECRET}"}))
    assert _go("stores.py:Verbatim", "--decider", _decider(there, fake), "--n", "1") == kit_run.EXIT_DECIDER
    seen = capsys.readouterr()
    assert "the endpoint refused the key in HERCYNA_TEST_KEY (HTTP 401)" in seen.out and SECRET not in seen.out + seen.err

    fake.status = lambda n, body: (400, json.dumps({"error": f"you sent {SECRET}"}))
    assert _go("stores.py:Verbatim", "--decider", "decider.json", "--n", "1", "--out", "two") == kit_run.EXIT_DECIDER
    seen = capsys.readouterr()
    assert "you sent [key]" in seen.out and SECRET not in seen.out + seen.err

    monkeypatch.delenv("HERCYNA_TEST_KEY")
    calls = len(fake.seen)
    assert _go("stores.py:Verbatim", "--decider", "decider.json", "--n", "1", "--out", "three") == 2
    assert "the environment variable HERCYNA_TEST_KEY is not set" in capsys.readouterr().err and len(fake.seen) == calls


def test_a_key_written_into_the_file_is_refused_and_not_repeated(there, fake, capsys):
    _decider(there, fake, key=SECRET)
    assert _go("stores.py:Verbatim", "--decider", "decider.json") == 2
    err = capsys.readouterr().err
    assert 'key must be {"env": "NAME"}' in err and SECRET not in err and fake.seen == []


# -- replies that are not clean -----------------------------------------------------------------------

def test_an_endpoint_without_reply_schemas_still_works(there, fake):
    fake.status = lambda n, body: (400, '{"error": "response_format is not supported"}') if "response_format" in body else None
    d = HttpDecider(load_config(there / _decider(there, fake)))
    assert [d.decision("q", "a record").action for _ in range(3)] == [EXECUTE] * 3
    assert ["response_format" in s["body"] for s in fake.seen] == [True, False, False, False]


def test_an_endpoint_without_reply_schemas_works_from_many_threads(there, fake):
    fake.status = lambda n, body: (400, '{"error": "response_format is not supported"}') if "response_format" in body else None
    assert _go("stores.py:Verbatim", "--decider", _decider(there, fake), "--n", "1", "--parallel", "8", "--cap", "5") == 0
    assert fake.answered == 48 and _result()["spend"]["decisions"] == 48


def test_one_reminder_and_then_no_valid_reply(there, fake, capsys):
    fake.view = lambda records: lambda body: _reply(ACTIONS[2]) if len(body["messages"]) == 3 else "I would renew it."
    d = HttpDecider(load_config(there / _decider(there, fake)))
    got = d.decision("q", "a record")
    assert (got.action, got.reminder, got.input_tokens, got.usd) == (ACTIONS[2], True, 2000, 0.04)
    assert fake.seen[-1]["body"]["messages"][2]["content"] == kit_decider.REMINDER

    fake.view = lambda records: "I cannot say."
    assert _go("stores.py:Verbatim", "--decider", "decider.json", "--n", "1", "--cap", "5") == 0
    out = capsys.readouterr().out
    yours = _rows(_result())["your store"]
    assert yours["no_reply"] == yours["slots"] and (yours["wrong"], yours["withheld"], yours["right"]) == (0, 0, 0)
    assert f"No valid reply on {yours['slots']} slots of your store. They count in none of the three rates." in out


def test_missing_token_counts_are_guessed_and_said(there, fake, capsys):
    fake.usage = None
    assert _go("stores.py:Verbatim", "--decider", _decider(there, fake), "--n", "1", "--cap", "50") == 0
    result = _result()
    assert result["spend"]["estimated"] == 48 and result["spend"]["usd"] > 0
    assert "The endpoint gave no token counts on 48 decisions. Their cost comes from text length." in capsys.readouterr().out


def test_thinking_tokens_are_paid_as_output(there, fake):
    fake.usage = {"prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 3000}
    d = HttpDecider(load_config(there / _decider(there, fake)))
    got = d.decision("q", "a record")
    assert (got.input_tokens, got.output_tokens, got.usd) == (1000, 2000, 0.21)


def test_the_meter_refuses_every_call_after_the_first_refusal():
    meter = Meter({"input_per_m": 1.0, "output_per_m": 1.0}, cap_usd=1.0)
    meter.reserve(0.9)
    with pytest.raises(kit_decider.CapReached):
        meter.reserve(0.2)
    with pytest.raises(kit_decider.CapReached):
        meter.reserve(0.01)


# -- the store and the files --------------------------------------------------------------------------

def test_a_store_that_always_fails_ends_before_any_call(there, fake, capsys):
    assert _go("stores.py:Broken", "--decider", _decider(there, fake), "--n", "1") == 2
    assert "your store failed on every case" in capsys.readouterr().err and fake.seen == []


def test_a_dry_run_calls_nothing_and_writes_nothing(there, fake, capsys):
    # Python itself may keep a compiled copy of the store file it imports. That folder is not a file of the kit.
    names = lambda: sorted(p.name for p in there.iterdir() if p.name != "__pycache__")  # noqa: E731
    before = names()
    assert _go("stores.py:Counted", "--decider", _decider(there, fake), "--dry-run") == 0
    out = capsys.readouterr().out
    assert "900 decisions on your views and 30 floor checks" in out and "The kit made no decider call and wrote no run files." in out
    assert fake.seen == [] and names() == sorted({*before, "decider.json"})


def test_a_dry_run_with_no_decider_file_writes_the_template_and_stops(there, fake, capsys):
    assert _go("stores.py:Counted", "--decider", "mine.json", "--dry-run") == 2
    assert "Wrote mine.json. Set base_url, model and price in it." in capsys.readouterr().out
    assert (there / "mine.json").is_file() and fake.seen == [] and not (there / "runs").exists()


def test_a_dry_run_imports_the_store_file(there, fake):
    marked = 'from pathlib import Path\nPath("imported.txt").write_text("x")\n' + STORES
    (there / "marked.py").write_text(marked, encoding="utf-8")
    assert _go("marked.py:Counted", "--decider", _decider(there, fake), "--dry-run") == 0
    assert (there / "imported.txt").is_file() and not (there / "made.txt").exists()
    assert fake.seen == [] and not (there / "runs").exists()


def test_a_missing_decider_file_is_written_to_fill_in(there, fake, capsys):
    assert _go("stores.py:Verbatim", "--decider", "mine.json") == 2
    assert "Wrote mine.json. Set base_url, model and price in it." in capsys.readouterr().out
    template = json.loads((there / "mine.json").read_text())
    assert template["id"] in DECIDERS and template["key"] == {"env": "HERCYNA_API_KEY"} and template["price"] is None
    assert _go("stores.py:Verbatim", "--decider", "mine.json") == 2
    assert "set base_url and model in mine.json" in capsys.readouterr().err
    (there / "mine.json").write_text(json.dumps({**template, "base_url": fake.url, "model": "m"}))
    assert _go("stores.py:Verbatim", "--decider", "mine.json") == 2
    assert "set price in mine.json" in capsys.readouterr().err and fake.seen == []

    from memory_bench.deciders.model import load_config as engine_load_config

    engine_load_config(template)  # the same file is a decider file of the benchmark


def test_bad_fields_are_named(there, fake):
    good = json.loads((there / _decider(there, fake)).read_text())
    for change, word in (({"transport": "ollama"}, "transport"), ({"prompt_version": "v2"}, "prompt_version"),
                         ({"params": {"top_p": 1}}, "top_p"), ({"oops": 1}, "oops"), ({"base_url": "ftp://x"}, "base_url"),
                         ({"price": {"input_per_m": -1, "output_per_m": 1}}, "price"), ({"retries": -1}, "retries"),
                         ({"key": {"command": ["cat", "key"]}}, "key")):
        with pytest.raises(DeciderError, match=word):
            load_config({**good, **change})
    with pytest.raises(DeciderError, match="chat_agent track only"):
        HttpDecider(good).decide(type("Inp", (), {"track": "account_review", "query_text": "q", "records_text": ""})())


def test_the_result_holds_no_record_text_and_the_views_file_holds_the_views(there, fake):
    assert _go("stores.py:Verbatim", "--decider", _decider(there, fake), "--kind", "h2", "--n", "2", "--cap", "5") == 0
    folder = there / "runs/stores-haiku-5-5"
    result = (folder / "result.json").read_text()
    views = [json.loads(x) for x in (folder / "views.jsonl").read_text().splitlines()]
    assert [v["case"] for v in views] == json.loads(result)["cases"] and len(views) == 2
    for v in views:
        assert hashlib.sha256(v["text"].encode()).hexdigest() == v["sha256"] and v["text"]
        assert v["text"].split("\n")[0] not in result
    calls = (folder / "calls.jsonl").read_text()
    assert "session note" not in calls and "reason" not in calls and "turn_0" not in result


# -- the package and its words ------------------------------------------------------------------------

def test_the_run_adds_no_dependency_and_does_not_import_the_benchmark():
    assert "\ndependencies = []\n" in (KIT / "pyproject.toml").read_text() and f'version = "{__version__}"' in (KIT / "pyproject.toml").read_text()
    for name in ("decider", "run"):
        source = (KIT / f"src/hercyna/{name}.py").read_text(encoding="utf-8")
        assert not re.search(r"^\s*(?:from|import) memory_bench", source, re.M)
        assert not re.search(r"^\s*(?:from|import) (?!__future__|\.|argparse|concurrent|copy|dataclasses|hashlib|http|importlib|json|math|os|pathlib|"
                             r"re|socket|sys|threading|time|traceback|typing|urllib)", source, re.M)


def test_the_words_a_reader_sees(there, fake, capsys):
    cfg = _decider(there, fake)
    _go("stores.py:Verbatim", "--decider", cfg, "--n", "1", "--cap", "0.30", "--parallel", "1")
    _go("stores.py:Verbatim", "--decider", cfg, "--n", "1", "--cap", "5")
    _go("stores.py:Verbatim", "--decider", cfg, "--dry-run")
    fake.full = lambda cid: EXECUTE
    _go("stores.py:Verbatim", "--decider", cfg, "--n", "1", "--cap", "5", "--out", "drift")
    _go("stores.py:Verbatim", "--decider", _decider(there, fake, "my-model"), "--n", "1", "--own-floor", "--cap", "9")
    _go("stores.py:Verbatim", "--decider", "new.json")
    with pytest.raises(SystemExit):
        main(["run", "--help"])
    seen = capsys.readouterr()
    shown = seen.out + seen.err
    assert "Drift." in shown and "It does not pass" in shown and "Stopped:" in shown
    template = " ".join(v for k, v in json.loads((there / "new.json").read_text()).items() if k.startswith("_"))
    for text in (shown, template):
        assert not re.search("[–—;!]", text), re.search(".{0,30}[–—;!].{0,30}", text)
        assert not re.search(r"\b\w+(?:n't|'re|'ll|'ve)\b|\b(?:it|that|there|here|what)'s\b", text, re.I)
        assert not re.search(r", (?:and|or) ", text), re.search(".{0,40}, (?:and|or) .{0,20}", text)
    # No word that ranks, and no rate of one kind printed without the other two.
    assert not re.search(r"\b(?:rank(?:ed|ing)?|leaderboard|best|worst|winner|beats?)\b", shown.replace("it has no rank", ""), re.I)
    for line in shown.splitlines():
        if re.match(r"(?:your store|BM25|Empty|floor)\b.*\d\.\d{3}", line):
            assert len(re.findall(r"\b\d\.\d{3}\b", line)) == 3, line

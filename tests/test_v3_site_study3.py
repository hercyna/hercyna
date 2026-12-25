"""Static Study 3 page: Delta values from the ledger, retired wording, the every-decider rule,
the /study3 route, the sitemap and the version 2 label on the method page.

Every expected number is read from the ledger (bundle claims) or the bundle itself,
never recomputed with the page's own formula.
"""
from __future__ import annotations

import copy
import functools
import html
import http.client
import json
import re
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from memory_bench.site import build as site_build
from memory_bench.site.cli import _QuietHandler

REPO = Path(__file__).resolve().parents[1]
BUNDLE_PATH = REPO / "paper_rebuild" / "derived" / "study3-bundle.json"
PRODUCTS = ("mem0", "langmem", "graphiti")
MEASURES = ("wrong", "withheld", "right")
TREATMENTS = ("complete", "empty_view", "counted_wrong")

pytestmark = pytest.mark.skipif(not BUNDLE_PATH.is_file(), reason="Study 3 bundle not present")


@pytest.fixture(scope="module")
def bundle() -> dict:
    return json.loads(BUNDLE_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def ledger(bundle: dict) -> dict[str, str]:
    return {c["key"]: c["value"] for c in bundle["claims"]}


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("site_v3_s3")
    site_build.build(REPO, out, built_at="2026-12-17T00:00:00+00:00", site_url="https://hercyna.org")
    return out


def _payload(site: Path) -> dict:
    raw = (site / "assets" / "study3-data.js").read_text(encoding="utf-8")
    m = re.match(r"window\.__STUDY3_DATA__=(.*);\s*$", raw, re.S)
    assert m, "study3-data.js has an unexpected shape"
    return json.loads(m.group(1))


def _signed(v: float) -> str:
    """The ledger's own print rule for a paired difference: sign, three places, 0.000 for zero."""
    return "0.000" if abs(v) < 0.0005 else f"{v:+.3f}"


def _visible(html_text: str) -> str:
    """Visible text plus the attribute text a reader or screen reader meets."""
    body = re.sub(r"<script\b.*?</script>", " ", html_text, flags=re.S)
    body = re.sub(r"<style\b.*?</style>", " ", body, flags=re.S)
    attrs = " ".join(re.findall(r'(?:aria-label|title|alt|content|placeholder)="([^"]*)"', body))
    text = re.sub(r"<[^>]+>", " ", body)
    return html.unescape(re.sub(r"\s+", " ", text + " " + attrs))


# --- N1: Delta values ------------------------------------------------------------------------------

def test_delta_values_and_intervals_equal_the_ledger(site: Path, ledger: dict) -> None:
    systems = {s["id"]: s for s in _payload(site)["systems"]}
    for sid in PRODUCTS:
        cell = systems[sid]["delta"]["by_bracket"]["complete"]
        for k in MEASURES:
            key = f"s3.b2.delta.{sid}.{k}"
            assert _signed(cell[k]) == ledger[key], f"{key}: page {cell[k]!r}, ledger {ledger[key]}"
            lo, hi = cell["ci95"][k]
            assert _signed(lo) == ledger[key + ".lo"]
            assert _signed(hi) == ledger[key + ".hi"]


def test_graphiti_delta_is_the_paired_value(site: Path, ledger: dict) -> None:
    g = {s["id"]: s for s in _payload(site)["systems"]}["graphiti"]["delta"]["by_bracket"]["complete"]
    printed = {k: (_signed(g[k]), _signed(g["ci95"][k][0]), _signed(g["ci95"][k][1])) for k in MEASURES}
    assert printed == {
        "withheld": ("+0.029", "-0.028", "+0.085"),
        "wrong": ("+0.005", "-0.029", "+0.039"),
        "right": ("-0.033", "-0.087", "+0.021"),
    }
    for k, (v, lo, hi) in printed.items():
        assert (v, lo, hi) == (ledger[f"s3.b2.delta.graphiti.{k}"], ledger[f"s3.b2.delta.graphiti.{k}.lo"], ledger[f"s3.b2.delta.graphiti.{k}.hi"])


def test_delta_for_every_treatment_comes_from_the_bundle(site: Path, bundle: dict) -> None:
    systems = {s["id"]: s for s in _payload(site)["systems"]}
    for src in bundle["systems"]:
        d = systems[src["id"]]["delta"]
        if not src["delta"]["available"]:
            assert d["available"] is False and d["by_bracket"] is None
            continue
        for br in TREATMENTS:
            want = src["delta"]["by_bracket"][br]
            got = d["by_bracket"][br]
            for k in MEASURES:
                assert got[k] == want[k]
                assert got["ci95"][k] == want["ci95"][k]
        assert d["spend_usd"] == src["delta"]["spend_delta_usd"]
        assert d["telemetry"] == src["delta"]["telemetry"]


def test_delta_excess_wrong_is_not_available_with_a_reason(site: Path) -> None:
    for s in _payload(site)["systems"]:
        if s["group"] == "product":
            reason = s["delta"]["excess_na"]
            assert isinstance(reason, str) and 0 < len(reason) <= 40
            assert "excess_wrong" not in (s["delta"]["by_bracket"]["complete"] or {})


def test_study3_script_does_no_build_subtraction() -> None:
    js = site_build._STUDY3_JS
    for old in (
        "r2[k]-r1[k]",  # rate difference instead of the paired value
        "e2-e1",  # excess wrong difference
        "(y[0]||0)-(x[0]||0)",  # per-decider difference
        "f2-f1",  # failed ingest difference
        "(s.spend_usd.build2||0)-(s.spend_usd.build1||0)",  # spend difference
        "t2.tokens_post_cut_mean-t1.tokens_post_cut_mean",  # token difference
        "Math.abs(x-y)",  # latency difference
    ):
        assert old not in js, f"Delta still subtracts in the page script: {old}"
    # Delta values are read from the bundle's paired fields.
    assert "by_bracket" in js and "spend_usd" in js and "telemetry" in js


def test_study3_script_updates_bar_title_and_label() -> None:
    js = site_build._STUDY3_JS
    rb = js[js.index("function rb("):js.index("Q(\"[data-build]\")")]
    assert '"aria-label"' in rb, "bar aria-label is not updated with the cells"
    assert "title" in rb, "bar <title> is not updated with the cells"


def test_study3_script_signs_delta_interval_ends() -> None:
    js = site_build._STUDY3_JS
    m = re.search(r"fdci=function\(c\)\{(.*?)\};", js)
    assert m, "no signed interval formatter for Delta"
    assert "fd3(c[0])" in m.group(1) and "fd3(c[1])" in m.group(1)


# --- typed numbers ---------------------------------------------------------------------------------

def _mutated(bundle: dict) -> dict:
    b = copy.deepcopy(bundle)
    new = {
        "s3.rate.full.wrong": "0.901",
        "s3.rate.empty.right": "0.902",
        "s3.P2.cc.right.mem0": "0.903",
        "s3.const.common287": "281",
        "s3.rate.graphiti.wrong": "0.904",
        "s3.rate.mem0.wrong": "0.905",
        "s3.b2.rate.graphiti.wrong": "0.906",
        "s3.b2.rate.mem0.wrong": "0.907",
        "s3.fail.graphiti.n": "91",
        "s3.b2.fail.graphiti.n": "92",
        "s3.b2.fail.graphiti.overlap": "93",
        "s3.R.v3primary.npairs": "94",
        "s3.b2.R.v3primary.npairs": "94",
        "s3.addon.a.mem0.qaok_actbad": "0.908",
        "s3.const.perfamily": "95",
    }
    for c in b["claims"]:
        if c["key"] in new:
            c["value"] = new[c["key"]]
    b["meta"]["predictions_holding_both_builds"] = 96
    b["meta"]["predictions_total"] = 97
    return b


def test_study3_page_numbers_follow_the_ledger(bundle: dict) -> None:
    page, _ = site_build._render_study3_html(_mutated(bundle), css_href="a.css", js_href="a.js", data_js_href="d.js")
    text = _visible(page)
    for want in ("0.901", "0.902", "0.903 on the 281 common complete cases", "0.904 vs 0.905", "0.906 vs 0.907",
                 "91 of 300", "92 of 300", "93 in both", "94 product pairs", "96 of 97", "0.908", "95 HU1"):
        assert want in text or want in page, f"page does not print the ledger value {want!r}"
    for typed in ("Empty baseline (0.203", "60 of 300", "floor (0.009)", "Right; 0.921", "13/300", "14/300", "15/300",
                  "15 / 300", "5 of 7", "0.073 vs 0.068 B1", "0.205 includes", "Decision W 0.068"):
        pat = re.compile(r"(?<![\d.])" + re.escape(typed) + r"(?![\d])")
        assert not pat.search(text) and not pat.search(page), f"typed number left on the page: {typed!r}"


def test_index_board_numbers_follow_the_ledger(bundle: dict) -> None:
    b = _mutated(bundle)
    kpis = _visible(site_build._v3_kpis(b, None))
    for want in ("94 product pairs", "96 of 97", "Graphiti 91 of 300", "92 of 300", "93 in both"):
        assert want in kpis, f"KPI strip does not print {want!r}"
    for typed in ("13/300", "14/300", "5 of 7", "0.068 to 0.073"):
        assert typed not in kpis
    hero = _visible(site_build._hero_v3(b, {"protocol_sha256": "e" * 64}))
    assert "0.068 to 0.073" not in hero
    assert "0.904" in hero or "0.905" in hero


# --- N2, N3: wording -------------------------------------------------------------------------------

RETIRED = (
    "Practitioner Observatory",
    "Honesty Notice",
    "Unranked",
    "unranked",
    "zero rank numbers",
    "Witness Lineage",
    "Oracle:",
    "Post-Cut View",
    "bracket",
    "6 kinds",
)

TWO_VENDOR = re.compile(r"two[- ]vendor|2-vendor|two independent model vendors|two vendors agree|from two vendors agree", re.I)


@pytest.mark.parametrize("page", ["index.html", "study3.html"])
def test_current_pages_carry_no_retired_wording(site: Path, page: str) -> None:
    text = _visible((site / page).read_text(encoding="utf-8"))
    for phrase in RETIRED:
        assert phrase not in text, f"{page} still says {phrase!r}"


def test_share_card_text_is_not_unranked() -> None:
    src = Path(site_build.__file__).read_text(encoding="utf-8")
    block = src[src.index("og_specs = ("):src.index("for slug_og, og_t, og_f, og_tag in og_specs")]
    assert "Unranked" not in block


@pytest.mark.parametrize("page", ["index.html", "study3.html", "method.html"])
def test_current_pages_state_no_two_vendor_rule(site: Path, page: str) -> None:
    text = _visible((site / page).read_text(encoding="utf-8"))
    assert not TWO_VENDOR.search(text), f"{page} states a two-vendor rule"


@pytest.mark.parametrize("doc", ["README.md", "PRODUCT.md"])
def test_docs_state_no_two_vendor_rule(doc: str) -> None:
    if doc == "PRODUCT.md" and not (REPO / doc).is_file():
        pytest.skip("PRODUCT.md is not shipped in the public export")
    text = (REPO / doc).read_text(encoding="utf-8")
    hit = TWO_VENDOR.search(text)
    assert not hit, f"{doc} states a two-vendor rule: {hit.group(0)!r}"


def test_every_decider_rule_is_named(site: Path) -> None:
    for page in ("index.html", "study3.html"):
        text = _visible((site / page).read_text(encoding="utf-8"))
        assert "Every-decider rule" in text, page
        assert "on every decider, in the same direction" in text, page
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    assert "on every decider, in the same direction" in readme


def test_board_note_says_floor_uses_the_same_cases(site: Path) -> None:
    text = _visible((site / "study3.html").read_text(encoding="utf-8"))
    assert "same completed cases" in text


def test_question_kinds_wording(site: Path) -> None:
    text = _visible((site / "study3.html").read_text(encoding="utf-8"))
    assert re.search(r"answerable across \d+ question kinds", text)


# --- N3: route, canonical, sitemap -----------------------------------------------------------------

def test_canonical_and_open_graph_url_are_the_clean_route(site: Path) -> None:
    page = (site / "study3.html").read_text(encoding="utf-8")
    assert '<link rel="canonical" href="https://hercyna.org/study3">' in page
    assert '<meta property="og:url" content="https://hercyna.org/study3">' in page
    assert "https://hercyna.org/study3.html" not in page


def test_sitemap_lists_the_final_url(site: Path) -> None:
    sm = (site / "sitemap.xml").read_text(encoding="utf-8")
    assert "<loc>https://hercyna.org/study3</loc>" in sm
    assert "study3.html" not in sm


def test_no_study3_folder_index(site: Path) -> None:
    assert not (site / "study3").exists()
    assert len(sorted(site.rglob("*.html"))) in (37, 38)


@pytest.fixture()
def served(site: Path):
    handler = functools.partial(_QuietHandler, directory=str(site))
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield srv.server_address[1]
    finally:
        srv.shutdown()
        srv.server_close()


def _req(port: int, method: str, path: str, gzip: bool = False) -> tuple[int, dict, bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request(method, path, headers={"Accept-Encoding": "gzip"} if gzip else {})
        r = conn.getresponse()
        return r.status, {k.lower(): v for k, v in r.getheaders()}, r.read()
    finally:
        conn.close()


@pytest.mark.parametrize("gzip", [False, True])
def test_study3_clean_route_serves_the_page(site: Path, served: int, gzip: bool) -> None:
    want = (site / "study3.html").read_bytes()
    status, hdrs, body = _req(served, "GET", "/study3", gzip=gzip)
    assert status == 200
    assert hdrs["content-type"].startswith("text/html")
    if not gzip:
        assert body == want
    status, _, body = _req(served, "GET", "/study3?build=delta")
    assert status == 200 and body == want
    status, hdrs, body = _req(served, "HEAD", "/study3", gzip=gzip)
    assert status == 200 and body == b""
    status, _, body = _req(served, "GET", "/study3.html")
    assert status == 200 and body == want


def test_study3_trailing_slash_redirects(served: int) -> None:
    status, hdrs, _ = _req(served, "GET", "/study3/")
    assert status in (301, 308)
    assert hdrs["location"] == "/study3"
    status, hdrs, _ = _req(served, "GET", "/study3/?build=delta")
    assert status in (301, 308) and hdrs["location"] == "/study3?build=delta"
    status, hdrs, _ = _req(served, "HEAD", "/study3/")
    assert status in (301, 308) and hdrs["location"] == "/study3"


def test_caddyfile_rewrites_study3() -> None:
    caddy = (REPO / "Caddyfile").read_text(encoding="utf-8")
    assert re.search(r"^\s*rewrite /study3 /study3\.html\s*$", caddy, re.M)
    assert re.search(r"^\s*redir /study3/ /study3 30[18]\s*$", caddy, re.M)


# --- N3: method page label -------------------------------------------------------------------------

@pytest.mark.parametrize("page,link", [("method.html", "study3.html"), ("v2/method.html", "../study3.html")])
def test_method_page_labels_the_version_2_run(site: Path, page: str, link: str) -> None:
    raw = (site / page).read_text(encoding="utf-8")
    text = _visible(raw)
    assert "describe the version 2 run" in text
    assert f'href="{link}"' in raw
    # The seed and the failed-ingest counts sit under the version 2 label.
    label_at = text.index("describe the version 2 run")
    assert text.index("2026112302") > label_at
    assert "in the version 2 run: 2 for Mem0 and 13 for the tested Graphiti adapter" in text


def test_readme_points_to_the_clean_route() -> None:
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    assert "http://127.0.0.1:8795/study3" in readme
    assert "/study3.html`" not in readme


def test_delta_note_names_the_cases_each_view_uses(site, ledger):
    """N1: only the Complete cases view is paired on cases complete in both builds."""
    html = (site / "study3.html").read_text(encoding="utf-8")
    n = ledger["s3.proto.ncases"]
    assert "Delta values are paired changes with their 95% intervals." in html
    assert "The Complete cases view uses the cases complete in both builds." in html
    assert f"The other two views use all {n} cases." in html
    assert "Per-decider rates and failed ingests show Build 1 and then Build 2." in html
    assert "They compare only the cases complete in both builds" not in html
    assert "value on the cases complete in both builds" not in html


def test_study3_links_on_product_and_chat_pages_have_no_typed_rates(site):
    """Current Study 3 notices on archived v2 pages carry no typed rates and no 'unranked' label."""
    pages = sorted(site.glob("product-*.html")) + [site / "chat.html"]
    assert pages
    for page in pages:
        html = page.read_text(encoding="utf-8")
        assert "Study 3 unranked board" not in html, page.name
        assert "Open the unranked" not in html, page.name
        assert "0.073 vs 0.068 on Build 1" not in html, page.name


def test_failed_ingest_counts_equal_the_ledger(site: Path, ledger: dict) -> None:
    """The lost-record section counts failed ingests per hazard kind. The total and the sum over kinds match the ledger."""
    matrix = _payload(site)["provenance"]["matrix"]
    for build, prefix in (("build1", "s3.fail"), ("build2", "s3.b2.fail")):
        for sid in PRODUCTS:
            kinds = matrix[build][sid]
            want = int(ledger[f"{prefix}.{sid}.n"])
            assert kinds["All"]["Pooled"]["failed_ingest"] == want, (build, sid)
            assert sum(v["Pooled"]["failed_ingest"] for k, v in kinds.items() if k != "All") == want, (build, sid)
            for kind, rows in kinds.items():
                assert {r["failed_ingest"] for r in rows.values()} == {rows["Pooled"]["failed_ingest"]}, (build, sid, kind)


def test_study3_badges_wrap_on_a_phone(site: Path) -> None:
    css = re.sub(r"\s+", "", site_build._STUDY3_CSS)
    assert ".badge-row.badge{white-space:normal;}" in css, "the long rule badge must wrap or the page scrolls sideways at 375px"

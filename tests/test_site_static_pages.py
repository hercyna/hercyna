"""Old static pages that stay public: changelog, method, corrections, terms and legal.

The changelog page leaves out an undated section, long file paths wrap on a phone, the method page opens with
Study 3, the version 2 hashes on the page equal what the repository records, and the pages name the address they
are served at.
"""
from __future__ import annotations

import html
import json
import re
from pathlib import Path

import pytest

from memory_bench.engine.freeze import protocol_sha256
from memory_bench.site import assets_gen
from memory_bench.site import build as site_build
from memory_bench.site.style import CSS

REPO = Path(__file__).resolve().parents[1]
BUNDLE_PATH = REPO / "paper_rebuild" / "derived" / "study3-bundle.json"
SITE_URL = "https://hercyna.org"
# The old pages that are served at an address with no ".html".
CLEAN_PAGES = ("coding", "chat", "method", "why", "v1", "changelog", "corrections", "terms", "legal")
FIVE_PAGES = ("method", "changelog", "corrections", "terms", "legal")

needs_study3 = pytest.mark.skipif(not BUNDLE_PATH.is_file(), reason="Study 3 bundle not present")


def _proto(version: str) -> dict:
    return json.loads((REPO / "protocol" / f"{version}.json").read_text(encoding="utf-8"))


def _text(page_html: str) -> str:
    body = re.sub(r"<(script|style)\b.*?</\1>", " ", page_html, flags=re.S)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", body)))


def _main(page_html: str) -> str:
    return re.search(r"<main\b.*?</main>", page_html, flags=re.S).group(0)


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("site_static_pages")
    site_build.build(REPO, out, built_at="2026-12-16T00:00:00+00:00", site_url=SITE_URL)
    return out


# --- changelog: an undated section is not a release ------------------------------------------------

CHANGELOG_WITH_UNRELEASED = """# Changelog

## Unreleased

Work on the main branch.

### Fixed

- **Draft fix:** not released yet.

## v9.1.0 (2026-12-21)

The newer release.

### Added

- **Kit:** a released line.

## Unreleased notes from an older branch

### Changed

- **Stray line:** must not join v9.1.0.

## v9.0.0 (2026-12-16)

### Added

- **Study:** an older released line.
"""


def test_changelog_parser_skips_an_unreleased_section(tmp_path: Path) -> None:
    path = tmp_path / "CHANGELOG.md"
    path.write_text(CHANGELOG_WITH_UNRELEASED, encoding="utf-8")
    entries = assets_gen.parse_changelog_entries(path)
    assert [(e["version"], e["date"]) for e in entries] == [("v9.1.0", "2026-12-21"), ("v9.0.0", "2026-12-16")]
    assert entries[0]["note"] == "The newer release."
    # The undated section between two releases does not add its lines to the release above it.
    assert [s["heading"] for s in entries[0]["sections"]] == ["Added"]
    assert entries[0]["sections"][0]["items"] == ["**Kit:** a released line."]
    dump = json.dumps(entries)
    for hidden in ("Unreleased", "Draft fix", "Stray line", "Work on the main branch"):
        assert hidden not in dump, hidden
    feed = assets_gen.build_atom_feed(entries, SITE_URL, "2026-12-21T00:00:00Z")
    assert "Draft fix" not in feed and "Stray line" not in feed and "Unreleased" not in feed


def test_changelog_page_skips_an_unreleased_section(tmp_path: Path) -> None:
    (tmp_path / "CHANGELOG.md").write_text(CHANGELOG_WITH_UNRELEASED, encoding="utf-8")
    page = site_build._changelog_page(tmp_path, protocol="v3")
    assert re.findall(r'<article class="step-card" id="([^"]+)">', page) == ["v9.1.0", "v9.0.0"]
    for hidden in ("Unreleased", "Draft fix", "Stray line"):
        assert hidden not in page, hidden


@needs_study3
def test_built_changelog_lists_every_dated_release_and_nothing_else(site: Path) -> None:
    source = (REPO / "CHANGELOG.md").read_text(encoding="utf-8")
    released = re.findall(r"^## (\S+) \(\d{4}-\d{2}-\d{2}\)", source, flags=re.M)
    assert released, "CHANGELOG.md has no dated release"
    for name in ("changelog.html", "v2/changelog.html"):
        page = (site / name).read_text(encoding="utf-8")
        assert re.findall(r'<article class="step-card" id="([^"]+)">', page) == released, name
        assert "Unreleased" not in _text(_main(page)), name
    assert "Unreleased" not in (site / "feed.xml").read_text(encoding="utf-8")


# --- a long file path wraps on a phone -------------------------------------------------------------

def test_inline_code_in_a_page_body_wraps() -> None:
    css = re.sub(r"\s+", "", CSS)
    # The changelog, terms and legal pages have no .col, so the rule must reach code under .doc.
    assert ".doccode{overflow-wrap:anywhere;}" in css, "a long file path would make the changelog scroll sideways"
    assert ".colcode{overflow-wrap:anywhere;}" in css


@needs_study3
def test_built_stylesheet_carries_the_wrap_rule_and_the_changelog_uses_it(site: Path) -> None:
    css = re.sub(r"\s+", "", (site / "assets" / "site.css").read_text(encoding="utf-8"))
    assert ".doccode{overflow-wrap:anywhere;}" in css
    page = (site / "changelog.html").read_text(encoding="utf-8")
    body = _main(page)
    assert '<div class="doc"' in body
    # The page still holds the long unbroken paths that the rule is for.
    assert "<code>results/v3/build2/chat_agent/_shared_views/</code>" in body


# --- the address a page is served at ---------------------------------------------------------------

def _canonical(page_html: str) -> str:
    return re.search(r'<link rel="canonical" href="([^"]*)">', page_html).group(1)


def _og_url(page_html: str) -> str:
    return re.search(r'<meta property="og:url" content="([^"]*)">', page_html).group(1)


@needs_study3
@pytest.mark.parametrize("stem", CLEAN_PAGES)
def test_canonical_and_og_url_have_no_file_ending(site: Path, stem: str) -> None:
    page = (site / f"{stem}.html").read_text(encoding="utf-8")
    assert _canonical(page) == f"{SITE_URL}/{stem}"
    assert _og_url(page) == f"{SITE_URL}/{stem}"


def test_clean_canonical_list_is_the_served_list() -> None:
    assert site_build.CLEAN_CANONICAL == {f"{stem}.html": stem for stem in CLEAN_PAGES}


@needs_study3
def test_pages_served_by_file_name_keep_it(site: Path) -> None:
    home = (site / "index.html").read_text(encoding="utf-8")
    assert _canonical(home) == f"{SITE_URL}/" and _og_url(home) == f"{SITE_URL}/"
    products = sorted(site.glob("product-*.html"))
    assert products
    for path in products:
        page = path.read_text(encoding="utf-8")
        assert _canonical(page) == f"{SITE_URL}/{path.name}", path.name
        assert _og_url(page) == f"{SITE_URL}/{path.name}", path.name
    # A /v2/ copy points at the one indexed address of its page.
    for stem in ("method", "changelog", "corrections"):
        assert _canonical((site / "v2" / f"{stem}.html").read_text(encoding="utf-8")) == f"{SITE_URL}/{stem}"
    chat = (site / "chat.html").read_text(encoding="utf-8")
    ld = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', chat, flags=re.S).group(1))
    assert ld["url"] == _canonical(chat)


# --- method page: Study 3 first, the earlier versions as an archive -----------------------------------

@needs_study3
def test_method_page_opens_with_study3(site: Path) -> None:
    raw = (site / "method.html").read_text(encoding="utf-8")
    body = _main(raw)
    text = _text(body)
    lead = "Study 3 is the current registered study."
    assert lead in text
    order = [text.index(lead), text.index("Version 2 (archive)"), text.index("describe the version 2 run"),
             text.index("2026112302"), text.index("Version 1 (archive)")]
    assert order == sorted(order), "Study 3 comes first, then the version 2 archive, then the version 1 archive"
    note = re.search(r'<div class="pending" role="note" id="study3-current">.*?</div>', body, flags=re.S).group(0)
    assert body.index(note) < body.index("<h2>")
    assert 'href="study3.html"' in note
    v3_sha8 = _proto("v3")["protocol_sha256"][:8]
    assert f"<code>protocol/v3.json</code> freezes it and its hash starts <code>{v3_sha8}</code>" in note
    assert "Version 2 run</strong>" not in raw, "the page no longer opens with a version 2 note"


@needs_study3
def test_method_page_files_both_earlier_versions_under_archive_headings(site: Path) -> None:
    body = _main((site / "method.html").read_text(encoding="utf-8"))
    col = body[body.index('<div class="col">'):body.index('<section id="limits">')]
    assert re.findall(r"<h2>(.*?)</h2>", col) == ["Version 2 (archive)", "Version 1 (archive)"]
    # Each version has its own "The question" section under its archive heading.
    assert col.count("<h3>The question</h3>") == 2
    v2_part = col[col.index("<h2>Version 2 (archive)</h2>"):col.index("<h2>Version 1 (archive)</h2>")]
    assert "<h3>Frozen before the run</h3>" in v2_part and "in the version 2 run: 2 for Mem0 and 13 for the tested Graphiti adapter" in v2_part


@needs_study3
def test_v2_copy_of_the_method_page_stays_the_archive(site: Path) -> None:
    raw = (site / "v2" / "method.html").read_text(encoding="utf-8")
    assert 'id="study3-current"' not in raw
    text = _text(_main(raw))
    assert "Version 2 (archive)" in text and "describe the version 2 run" in text
    assert 'href="../study3.html"' in _main(raw)


# --- method and corrections pages: one account of the version 2 hashes ------------------------------

def _prefix_sha8(proto: dict, last_step: int) -> str:
    steps = {k: v for k, v in proto["steps"].items() if int(k) <= last_step}
    return protocol_sha256(steps)[:8]


@needs_study3
def test_method_page_states_the_version_2_hashes_the_repository_records(site: Path) -> None:
    p2 = _proto("v2")
    today_sha8, n_steps = p2["protocol_sha256"][:8], len(p2["steps"])
    assert protocol_sha256(p2["steps"])[:8] == today_sha8

    # The hash the run was scored under: every released cell and the pooled verdict record it.
    manifests = sorted((REPO / "results" / "table" / "v2" / "chat_agent").glob("*/*/manifest.json"))
    if not manifests:
        pytest.skip("version 2 table cells are not present")
    recorded = {json.loads(m.read_text(encoding="utf-8"))["protocol"]["protocol_sha256"] for m in manifests}
    steps_run = {tuple(json.loads(m.read_text(encoding="utf-8"))["protocol"]["steps"]) for m in manifests}
    verdict = json.loads((REPO / "results" / "verdicts" / "v2-chat-agent.json").read_text(encoding="utf-8"))
    assert recorded == {verdict["pool"]["protocol_sha256"]}
    assert steps_run == {tuple(str(i) for i in range(1, 9))}
    run_sha8 = next(iter(recorded))[:8]
    assert run_sha8 == _prefix_sha8(p2, 8)

    for name in ("method.html", "v2/method.html"):
        text = _text(_main((site / name).read_text(encoding="utf-8")))
        assert f"record the hash of steps 1 to 8. That hash starts {run_sha8} ." in text, name
        assert f"After step 10 the hash started {_prefix_sha8(p2, 10)} ." in text, name
        assert f"The file protocol/v2.json holds {n_steps} steps today and its hash starts {today_sha8} ." in text, name
        assert "Three steps came after the run." in text and n_steps - 8 == 3, name
        assert "10 append-only steps" not in text, name
        # Every 8-character hash in the version 2 paragraph is one of the three the paragraph explains.
        para = text[text.index("Protocol v2 hashed inputs"):text.index("Version 1 (archive)")]
        assert set(re.findall(r"\b[0-9a-f]{8}\b", para)) == {run_sha8, _prefix_sha8(p2, 10), today_sha8}, name

    # The frozen-values column names the same hash for the file as the text does.
    aside = (site / "method.html").read_text(encoding="utf-8")
    assert f"<code>protocol/v2.json</code> · hash <code>{today_sha8}</code>" in aside


@needs_study3
@pytest.mark.parametrize("name", ["corrections.html", "v2/corrections.html"])
def test_corrections_page_names_each_protocol_by_the_hash_of_its_file(site: Path, name: str) -> None:
    body = _main((site / name).read_text(encoding="utf-8"))
    want = ", ".join(f"<code>{v} {_proto(v)['protocol_sha256'][:8]}</code>" for v in ("v3", "v2"))
    want += f", or <code>v1 {_proto('v1')['protocol_sha256'][:8]}</code>"
    assert f"protocol hash ({want}), and affected metric or file." in body
    assert _prefix_sha8(_proto("v2"), 10) not in body, "the hash after step 10 is not the hash of the file today"


# --- accessibility of the old page frame -----------------------------------------------------------

@needs_study3
def test_bibtex_block_on_the_method_page_takes_keyboard_focus(site: Path) -> None:
    body = _main((site / "method.html").read_text(encoding="utf-8"))
    assert '<pre tabindex="0" role="region" aria-label="BibTeX entry"><code>@software{' in body


@needs_study3
@pytest.mark.parametrize("stem", FIVE_PAGES)
def test_frame_landmarks_have_names(site: Path, stem: str) -> None:
    raw = (site / f"{stem}.html").read_text(encoding="utf-8")
    # The rail is the only complementary landmark with this name on the page.
    labels = re.findall(r"<aside\b[^>]*\baria-label=\"([^\"]*)\"", raw)
    assert labels.count("Site menu") == 1
    assert '<aside class="rail" aria-label="Site menu">' in raw
    assert len(re.findall(r"<aside\b(?![^>]*aria-label)", raw)) <= 1, "two unnamed asides would be the same landmark"
    # The notice bar is a named region, so it is inside a landmark.
    bar = re.search(r'<div class="disc-bar"[^>]*>', raw).group(0)
    assert 'role="region"' in bar and 'aria-label="Experimental benchmark notice"' in bar
    assert raw.index("</header>") < raw.index(bar) < raw.index("<main")


def test_updates_summary_meets_the_minimum_target_height() -> None:
    rule = re.search(r"\.updates-box summary \{([^}]*)\}", CSS).group(1)
    assert re.search(r"min-height:\s*24px", rule), "a pointer target must be at least 24 px tall"


# --- citation: the page names no release number for CITATION.cff ------------------------------------

@needs_study3
def test_citation_note_names_the_cited_release_and_no_number_for_citation_cff(site: Path) -> None:
    body = _main((site / "method.html").read_text(encoding="utf-8"))
    section = re.search(r'<section id="citation">.*?</section>', body, flags=re.S).group(0)
    cited = re.search(r"version = \{([^}]+)\}", html.unescape(section)).group(1)
    note = re.sub(r" ([.,)])", r"\1", _text(section.split('<div class="code-block">')[0])).replace("( ", "(")
    assert f"The entry below cites release {cited} of 2026-12-16." in note
    assert "The file CITATION.cff in the repository names the newest release." in note
    # CITATION.cff moves on with each release. A number beside its name would go stale, as "version 3.0.0" did.
    assert not re.search(r"CITATION\.cff \(version", note)

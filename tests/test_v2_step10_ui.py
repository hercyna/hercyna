"""v2 tests: protocol Step 10, the serve command and site UI checks."""

from __future__ import annotations

import gzip
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

from memory_bench.engine.freeze import check_protocol
from memory_bench.site.build import build as build_site

ROOT = Path(__file__).resolve().parents[1]
PROTOCOL = ROOT / "protocol" / "v2.json"

EXPECTED_PAGES = (
    "index.html",
    "v1.html",
    "chat.html",
    "coding.html",
    "method.html",
    "submit.html",
    "terms.html",
    "legal.html",
    "privacy.html",
    "changelog.html",
    "corrections.html",
    "404.html",
    "why.html",
    "about.html",
    "product-graphiti.html",
    "product-langmem.html",
    "product-mem0.html",
    "product-bm25.html",
    "product-dense-raw.html",
    "product-hybrid-bm25-dense.html",
    "product-recent.html",
    "product-empty.html",
)


class _DOMAuditParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.ids: set[str] = set()
        self.links: list[str] = []
        self.imgs: list[dict[str, str]] = []
        self.svgs: list[dict[str, str | bool]] = []
        self._svg_stack: list[dict[str, str | bool]] = []
        self._in_svg_title = False
        self._svg_title_buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        adict = {k: (v or "") for k, v in attrs}
        if adict.get("id"):
            self.ids.add(adict["id"])
        if tag in ("a", "link") and "href" in adict:
            self.links.append(adict["href"])
        if tag in ("script", "img", "source") and "src" in adict:
            self.links.append(adict["src"])
        if tag == "img":
            self.imgs.append(adict)
        if tag == "svg":
            rec: dict[str, str | bool] = {
                "hidden": adict.get("aria-hidden") == "true",
                "aria_label": adict.get("aria-label", "").strip(),
                "has_title": False,
            }
            self._svg_stack.append(rec)
        if tag == "title" and self._svg_stack:
            self._in_svg_title = True
            self._svg_title_buf = []

    def handle_data(self, data: str) -> None:
        if self._in_svg_title:
            self._svg_title_buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "title" and self._in_svg_title:
            if self._svg_stack and "".join(self._svg_title_buf).strip():
                self._svg_stack[-1]["has_title"] = True
            self._in_svg_title = False
        if tag == "svg" and self._svg_stack:
            self.svgs.append(self._svg_stack.pop())


def test_r12_step10_frozen_and_protocol_valid() -> None:
    """Step 10 freezes cause_split.py + excused_ingest_errors.json with all hashes valid."""
    assert check_protocol(PROTOCOL) == []
    proto = json.loads(PROTOCOL.read_text(encoding="utf-8"))
    assert "10" in proto["steps"]
    step10 = proto["steps"]["10"]
    assert set(step10["files"]) == {
        "src/memory_bench/diagnostics/cause_split.py",
        "configs/v2/excused_ingest_errors.json",
    }
    assert step10["values"]["steps_1_to_9_unchanged"] is True


def test_r12_ui_notes_present_and_clean() -> None:
    """docs/ui-notes.md covers 3 public benchmark URLs without banned phrasing."""
    notes = (ROOT / "docs" / "ui-notes.md").read_text(encoding="utf-8")
    for url in (
        "https://crfm.stanford.edu/helm/",
        "https://www.swebench.com/",
        "https://huggingface.co/spaces/open-llm-leaderboard/open_llm_leaderboard",
    ):
        assert url in notes
    assert "\u2014" not in notes
    assert not re.search(r"\b(ai[- ]generated|as an ai)\b", notes, re.I)


def test_r12_flagship_site_build_links_copy_alt_and_features(tmp_path: Path) -> None:
    """Full site build satisfies C2 copy, alt text, internal links, product pages, sorting, and pack links."""
    out = tmp_path / "site_out"
    manifest = build_site(ROOT, out, built_at="2026-11-25T15:30:00+00:00")
    for page in EXPECTED_PAGES:
        assert (out / page).is_file(), f"missing built page {page}"
        assert page in manifest["bytes"]

    parsed: dict[str, _DOMAuditParser] = {}
    for hp in sorted(out.glob("*.html")):
        txt = hp.read_text(encoding="utf-8")
        # Copy hygiene gates (fail on em dash, Rank #, banned AI wording).
        assert "\u2014" not in txt and "&mdash;" not in txt, f"em dash found in {hp.name}"
        assert "Rank #" not in txt, f"Rank # found in {hp.name}"
        assert not re.search(r"\b(ai[- ]generated|as an ai|generated[ ]by[ ]ai)\b", txt, re.I), (
            f"banned AI phrase found in {hp.name}"
        )

        p = _DOMAuditParser()
        p.feed(txt)
        parsed[hp.name] = p

        # Alt text / SVG text-alternative gate.
        for im in p.imgs:
            assert im.get("alt", "").strip(), f"img missing alt in {hp.name}: {im}"
        for sv in p.svgs:
            if not sv["hidden"]:
                assert sv["aria_label"] or sv["has_title"], f"visible svg missing label in {hp.name}"

        # Shared navigation & footer checks on every page.
        assert 'href="method.html"' in txt and 'href="method.html#limits"' in txt
        footers = re.findall(r"<footer\b.*?</footer>", txt, re.S)
        assert len(footers) == 1, f"expected one footer in {hp.name}, found {len(footers)}"
        assert "v3.0.0" in footers[0], f"footer version missing in {hp.name}"
        # Footer only: changelog.html names the old rc1 tags in its history.
        assert "rc1" not in footers[0], f"rc1 found in footer of {hp.name}"
        assert "Apache-2.0 / CC BY 4.0" in txt
        assert 'href="method.html#citation"' in txt
        expected_pack = 'packs/v1/protocol-v1.json' if hp.name == 'v1.html' else 'packs/v2/protocol-v2.json'
        assert f'href="{expected_pack}"' in txt

    # Internal link + fragment resolver across every HTML page.
    for pname, p in parsed.items():
        for raw_link in p.links:
            if not raw_link or raw_link.startswith(("http://", "https://", "data:", "mailto:")):
                continue
            path_part, _, frag = raw_link.partition("#")
            path_part = path_part.split("?", 1)[0]
            target_file = out / (path_part or pname)
            assert target_file.exists(), f"broken link in {pname}: {raw_link}"
            if frag:
                target_name = target_file.name
                assert target_name in parsed and frag in parsed[target_name].ids, (
                    f"broken fragment in {pname}: {raw_link}"
                )

    # C2.1 Hero above-the-fold CTA on index.html (Study 3 primary + Protocol v2 archived link)
    idx_txt = (out / "index.html").read_text(encoding="utf-8")
    assert 'href="study3.html#board">Explore Study 3 Board</a>' in idx_txt
    assert 'href="chat.html#chat-board">Protocol v2 (Archived Study 2)</a>' in idx_txt
    assert 'href="submit.html">Submit your memory</a>' in idx_txt

    # C2.2 Sortable & filterable table on chat.html
    chat_txt = (out / "chat.html").read_text(encoding="utf-8")
    assert 'data-sortable="1"' in chat_txt
    assert 'data-sort-col="wrong"' in chat_txt
    assert 'data-sort-col="withheld"' in chat_txt
    assert 'data-sort-col="right"' in chat_txt
    assert 'class="decider-select"' in chat_txt
    assert 'id="reproduce"' in chat_txt

    # C2.3 Stacked 5-cause bars on chat.html and proportional bars on index.html
    assert '<svg class="cause-svg"' in chat_txt
    assert '<svg class="bar-svg"' in idx_txt

    # C2.4 Product pages
    g_txt = (out / "product-graphiti.html").read_text(encoding="utf-8")
    assert "JSONDecodeError" in g_txt and "ctab2026112302-0036" in g_txt
    assert 'href="packs/v2/excused_ingest_errors.json"' in g_txt
    m_txt = (out / "product-mem0.html").read_text(encoding="utf-8")
    assert "AttributeError" in m_txt and "ctab2026112302-0025" in m_txt

    # C2.5 Submit worked example
    sub_txt = (out / "submit.html").read_text(encoding="utf-8")
    assert "ToyKeywordAdapter" in sub_txt
    assert "Step 1:" in sub_txt and "Step 4:" in sub_txt
    assert "uv run bench site serve --dir site/dist --port 8795" in sub_txt


def test_r12_site_serve_cli_loopback(tmp_path: Path) -> None:
    """bench site serve binds loopback and serves built HTML cleanly."""
    out = tmp_path / "dist"
    build_site(ROOT, out, built_at="2026-11-25T15:30:00+00:00")
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "memory_bench.cli",
            "site",
            "serve",
            "--dir",
            str(out),
            "--host",
            "127.0.0.1",
            "--port",
            "0",
        ],
        cwd=str(ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
    )
    try:
        assert proc.stdout is not None
        line = proc.stdout.readline().strip()
        m = re.search(r"http://127\.0\.0\.1:(\d+)/", line)
        assert m is not None, f"unexpected stdout: {line!r}"
        port = int(m.group(1))
        time.sleep(0.1)
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/index.html", timeout=5) as resp:
            assert resp.status == 200
            body = resp.read(2048).decode("utf-8")
            assert "Hercyna" in body
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/product-graphiti.html", timeout=5) as resp2:
            assert resp2.status == 200
        req_gz = urllib.request.Request(
            f"http://127.0.0.1:{port}/chat.html", headers={"Accept-Encoding": "gzip"}
        )
        with urllib.request.urlopen(req_gz, timeout=5) as resp3:
            assert resp3.status == 200
            assert resp3.headers.get("Content-Encoding") == "gzip"
            chat_html = gzip.decompress(resp3.read()).decode("utf-8")
            assert "Chat Agent Track" in chat_html
    finally:
        proc.terminate()
        proc.wait(timeout=5)

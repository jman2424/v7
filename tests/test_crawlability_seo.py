"""Tests for crawlability, stateless public caching, hub indexes, and indexable contact/policy pages."""
from __future__ import annotations

from html.parser import HTMLParser
import json
import re
from xml.etree import ElementTree

import pytest

from service.public_agentic import (
    AI_SEARCH_CRAWLERS,
    AI_TRAINING_CRAWLERS,
    get_comparison_pages,
    lastmod_for_path,
)
from service.public_resource_content import RESOURCE_PAGES
from service.public_site_content import SOLUTIONS

ORIGIN = "https://vertex-seven.com"
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class PageInspector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.title = ""
        self.meta: dict[str, str] = {}
        self.canonicals: list[str] = []
        self.jsonld: list[str] = []
        self.links: list[str] = []
        self.main_words: list[str] = []
        self._in_title = False
        self._in_jsonld = False
        self._in_main = False
        self._skip_depth = 0
        self._buf = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k: v or "" for k, v in attrs}
        if tag == "title":
            self._in_title = True
        elif tag == "meta":
            key = attr_map.get("name") or attr_map.get("property")
            if key:
                self.meta[key.lower()] = attr_map.get("content", "")
        elif tag == "link" and attr_map.get("rel") == "canonical":
            self.canonicals.append(attr_map.get("href", ""))
        elif tag == "script" and attr_map.get("type") == "application/ld+json":
            self._in_jsonld = True
            self._buf = ""
        elif tag == "main":
            self._in_main = True
        elif tag in {"script", "style"} and self._in_main:
            self._skip_depth += 1
        elif tag == "a" and attr_map.get("href"):
            self.links.append(attr_map["href"])

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        elif self._in_jsonld:
            self._buf += data
        elif self._in_main and self._skip_depth == 0:
            self.main_words.extend(re.findall(r"[A-Za-z0-9£']+", data))

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        elif tag == "script" and self._in_jsonld:
            self.jsonld.append(self._buf)
            self._in_jsonld = False
        elif tag == "main":
            self._in_main = False
        elif tag in {"script", "style"} and self._skip_depth > 0:
            self._skip_depth -= 1


def _collect_graph_ids(obj: object, defined: set[str], refs: set[str]) -> None:
    if isinstance(obj, dict):
        if "@id" in obj:
            if len(obj) == 1:
                refs.add(str(obj["@id"]))
            else:
                defined.add(str(obj["@id"]))
        for value in obj.values():
            _collect_graph_ids(value, defined, refs)
    elif isinstance(obj, list):
        for item in obj:
            _collect_graph_ids(item, defined, refs)


@pytest.fixture
def crawl_client(monkeypatch, request):
    monkeypatch.setenv("BASE_URL", ORIGIN)
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.delenv("RENDER", raising=False)
    monkeypatch.delenv("RENDER_EXTERNAL_HOSTNAME", raising=False)
    return request.getfixturevalue("app").test_client()


def test_robots_txt_allows_widget_js_and_security_txt_in_every_crawler_block(crawl_client):
    resp = crawl_client.get("/robots.txt")
    assert resp.status_code == 200
    assert "Set-Cookie" not in resp.headers
    assert "Cookie" not in resp.headers.get("Vary", "")
    assert resp.headers["Cache-Control"] == "public, max-age=3600, stale-while-revalidate=86400"

    blocks = [block.strip().splitlines() for block in resp.text.strip().split("\n\n") if "User-agent:" in block]
    assert len(blocks) == 3
    for block in blocks:
        assert "Allow: /widget.js" in block
        assert "Allow: /.well-known/security.txt" in block
        assert "Disallow: /widget" in block
        assert "Disallow: /.well-known/" in block
        assert "Disallow: /admin" in block
        assert "Disallow: /console" in block
    for crawler in (*AI_SEARCH_CRAWLERS, *AI_TRAINING_CRAWLERS):
        assert f"User-agent: {crawler}" in resp.text


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/about",
        "/faqs",
        "/pricing",
        "/ai-usage-pricing",
        "/solutions",
        "/solutions/website-chatbot",
        "/guides",
        "/guides/getting-started",
        "/guides/choosing-a-website-chatbot",
        "/compare",
        "/compare/v7-vs-live-chat",
        "/integrations",
        "/security",
        "/acceptable-use",
        "/terms",
        "/cookies",
    ],
)
def test_stateless_public_html_routes_emit_no_session_cookie_no_vary_cookie_and_public_cache(crawl_client, path):
    resp = crawl_client.get(path)
    assert resp.status_code == 200
    assert "Set-Cookie" not in resp.headers
    assert "Cookie" not in resp.headers.get("Vary", "")
    assert "X-Robots-Tag" not in resp.headers
    assert resp.headers["Cache-Control"] == "public, max-age=300, stale-while-revalidate=3600"


@pytest.mark.parametrize(
    "path",
    [
        "/robots.txt",
        "/sitemap.xml",
        "/llms.txt",
        "/llms-full.txt",
        "/.well-known/security.txt",
    ],
)
def test_discovery_endpoints_are_stateless_and_publicly_cacheable(crawl_client, path):
    resp = crawl_client.get(path)
    assert resp.status_code == 200
    assert "Set-Cookie" not in resp.headers
    assert "Cookie" not in resp.headers.get("Vary", "")
    assert resp.headers["Cache-Control"] == "public, max-age=3600, stale-while-revalidate=86400"


@pytest.mark.parametrize("path", ["/favicon.ico", "/widget.js", "/health", "/healthz", "/ready"])
def test_utility_stateless_endpoints_do_not_mint_session_cookies(crawl_client, path):
    resp = crawl_client.get(path)
    assert "Set-Cookie" not in resp.headers
    assert "Cookie" not in resp.headers.get("Vary", "")


@pytest.mark.parametrize(
    ("path", "allowed_statuses"),
    [
        ("/contact", {200}),
        ("/auth/session", {200}),
        ("/admin/login", {200, 303}),
    ],
)
def test_stateful_routes_still_set_csrf_session_and_never_cache_publicly(crawl_client, path, allowed_statuses):
    resp = crawl_client.get(path)
    assert resp.status_code in allowed_statuses
    assert "Set-Cookie" in resp.headers
    assert "public" not in resp.headers.get("Cache-Control", "").lower()


def test_render_external_hostname_forces_noindex_and_disables_public_caching(crawl_client, monkeypatch):
    monkeypatch.setenv("RENDER_EXTERNAL_HOSTNAME", "v7-demo.onrender.com")

    render_home = crawl_client.get("/", base_url="https://v7-demo.onrender.com")
    assert render_home.status_code == 200
    assert render_home.headers["X-Robots-Tag"] == "noindex, nofollow"
    assert "public" not in render_home.headers.get("Cache-Control", "").lower()

    render_sitemap = crawl_client.get("/sitemap.xml", base_url="https://v7-demo.onrender.com")
    assert render_sitemap.status_code == 200
    assert render_sitemap.headers["X-Robots-Tag"] == "noindex, nofollow"
    assert "public" not in render_sitemap.headers.get("Cache-Control", "").lower()

    prod_home = crawl_client.get("/", base_url="https://vertex-seven.com")
    assert prod_home.status_code == 200
    assert "X-Robots-Tag" not in prod_home.headers
    assert prod_home.headers["Cache-Control"] == "public, max-age=300, stale-while-revalidate=3600"


def test_sitemap_lastmod_dates_are_deterministic_and_not_fake_today(crawl_client, monkeypatch):
    import service.public_agentic as agentic

    # Ensure lastmod_for_path never depends on wall-clock datetime.now().
    class _ForbiddenDateTime:
        @classmethod
        def now(cls, *args, **kwargs):
            raise AssertionError("lastmod_for_path must not call datetime.now()")

    monkeypatch.setattr(agentic, "datetime", _ForbiddenDateTime)

    resp = crawl_client.get("/sitemap.xml")
    assert resp.status_code == 200
    tree = ElementTree.fromstring(resp.data)
    entries = {
        el.findtext("{*}loc"): el.findtext("{*}lastmod")
        for el in tree.findall("{*}url")
    }
    assert all(date_val and ISO_DATE_RE.fullmatch(date_val) for date_val in entries.values())
    # Distinct content modules have genuine distinct revision dates (not one stamped date).
    assert len(set(entries.values())) >= 3
    assert lastmod_for_path("/faqs") == entries[ORIGIN + "/faqs"]
    assert lastmod_for_path("/solutions") == entries[ORIGIN + "/solutions"]
    assert lastmod_for_path("/contact") == entries[ORIGIN + "/contact"]


@pytest.mark.parametrize(
    ("hub_path", "expected_children"),
    [
        ("/solutions", ["/solutions/" + slug for slug in SOLUTIONS]),
        (
            "/guides",
            ["/guides/getting-started", "/guides/choosing-a-website-chatbot"]
            + [p for p in RESOURCE_PAGES if p.startswith("/guides/")],
        ),
        ("/compare", list(get_comparison_pages().keys())),
    ],
)
def test_hub_index_pages_render_metadata_collection_graph_and_all_children(crawl_client, hub_path, expected_children):
    resp = crawl_client.get(hub_path, base_url="https://untrusted.example")
    assert resp.status_code == 200
    assert "X-Robots-Tag" not in resp.headers
    assert "Set-Cookie" not in resp.headers
    assert "untrusted.example" not in resp.text

    parsed = PageInspector()
    parsed.feed(resp.text)

    assert 50 <= len(parsed.title.strip()) <= 60, f"{hub_path} title len={len(parsed.title.strip())}: {parsed.title!r}"
    desc = parsed.meta.get("description", "")
    assert 135 <= len(desc) <= 155, f"{hub_path} desc len={len(desc)}: {desc!r}"
    assert parsed.canonicals == [ORIGIN + hub_path]
    assert parsed.meta.get("robots") == "index, follow"
    assert parsed.meta.get("og:title") == parsed.title.strip()
    assert parsed.meta.get("og:description") == desc
    assert parsed.meta.get("og:url") == ORIGIN + hub_path
    assert parsed.meta.get("twitter:card") == "summary_large_image"
    assert parsed.meta.get("twitter:title") == parsed.title.strip()

    for child in expected_children:
        assert child in parsed.links, f"{hub_path} missing link to {child}"

    assert len(parsed.jsonld) == 1
    graph_doc = json.loads(parsed.jsonld[0])
    assert graph_doc["@context"] == "https://schema.org"
    nodes = graph_doc["@graph"]
    defined: set[str] = set()
    refs: set[str] = set()
    _collect_graph_ids(nodes, defined, refs)
    assert refs <= defined, f"Dangling @ids on {hub_path}: {refs - defined}"

    types = {node.get("@type") for node in nodes}
    assert {"CollectionPage", "ItemList", "BreadcrumbList", "Organization", "WebSite"} <= types
    item_list = next(node for node in nodes if node.get("@type") == "ItemList")
    assert item_list["numberOfItems"] == len(expected_children)
    listed_urls = [item["url"] for item in item_list["itemListElement"]]
    assert listed_urls == [ORIGIN + child for child in expected_children]

    # Trailing slash 301 canonical redirect works on each hub route.
    redir = crawl_client.get(hub_path + "/")
    assert redir.status_code == 301
    assert redir.headers["Location"] == hub_path


def test_hub_routes_and_contact_appear_in_sitemap_and_llms_txt(crawl_client):
    sitemap = crawl_client.get("/sitemap.xml").text
    llms = crawl_client.get("/llms.txt").text
    for path in ("/solutions", "/guides", "/compare", "/contact"):
        assert f"<loc>{ORIGIN}{path}</loc>" in sitemap
        assert f"({ORIGIN}{path})" in llms


def test_acceptable_use_page_is_substantive_and_truthful(crawl_client):
    resp = crawl_client.get("/acceptable-use")
    assert resp.status_code == 200
    assert "X-Robots-Tag" not in resp.headers
    parsed = PageInspector()
    parsed.feed(resp.text)
    assert len(parsed.main_words) >= 450, f"Expected >= 450 words on /acceptable-use, got {len(parsed.main_words)}"
    assert "automated screening" in resp.text.lower()
    assert "personal review" in resp.text.lower()
    assert "support@vertex-seven.com" in resp.text


def test_contact_page_is_indexable_on_get_and_noindex_on_sent_or_error(crawl_client):
    resp = crawl_client.get("/contact", base_url="https://untrusted.example")
    assert resp.status_code == 200
    assert "X-Robots-Tag" not in resp.headers
    assert "untrusted.example" not in resp.text

    parsed = PageInspector()
    parsed.feed(resp.text)
    assert parsed.canonicals == [ORIGIN + "/contact"]
    assert parsed.meta.get("robots") == "index, follow"
    assert len(parsed.jsonld) == 1
    graph_doc = json.loads(parsed.jsonld[0])
    types = {node.get("@type") for node in graph_doc["@graph"]}
    assert "ContactPage" in types
    assert "BreadcrumbList" in types

    sent = crawl_client.get("/contact?sent=1")
    assert sent.status_code == 200
    assert sent.headers["X-Robots-Tag"] == "noindex, nofollow"
    sent_parsed = PageInspector()
    sent_parsed.feed(sent.text)
    assert sent_parsed.meta.get("robots") == "noindex, nofollow"

    # Validation error (400) on POST /contact also emits noindex, nofollow.
    from dataclasses import replace

    crawl_client.application.container.settings = replace(
        crawl_client.application.container.settings,
        PLATFORM_MARKETING_TENANT="EXAMPLE",
    )
    crawl_client.get("/contact")
    with crawl_client.session_transaction() as state:
        req_id = state["enquiry_request_id"]
    err = crawl_client.post(
        "/contact",
        data={"business_name": "Acme", "email": "not-an-email", "message": "short", "request_id": req_id},
    )
    assert err.status_code == 400
    assert err.headers["X-Robots-Tag"] == "noindex, nofollow"
    assert "public" not in err.headers.get("Cache-Control", "").lower()

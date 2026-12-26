"""Tests for Technical SEO, Agentic Readiness, Schema.org @graph, IndexNow, and headers."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import re
from urllib.robotparser import RobotFileParser
from xml.etree import ElementTree

import pytest

from app.middleware import NON_INDEXABLE_PREFIXES
from service.plan_catalog import PLANS, PUBLIC_AI_TOPUP_PENCE, public_plans
from service.public_agentic import (
    AI_SEARCH_CRAWLERS,
    AI_TRAINING_CRAWLERS,
    CONTENT_SIGNAL_VALUE,
    LLMS_LINK_HEADER,
    active_indexnow_key,
    build_contact_prefill,
    get_comparison_pages,
    v7_build_page_graph,
)
from service.public_resource_content import RESOURCE_PAGES
from service.public_site_content import SOLUTIONS

ORIGIN = "https://vertex-seven.com"
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@pytest.fixture
def agentic_client(monkeypatch, request):
    monkeypatch.setenv("BASE_URL", ORIGIN)
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.delenv("RENDER", raising=False)
    return request.getfixturevalue("app").test_client()


def test_robots_txt_has_ai_crawler_groups_content_signal_and_preserves_disallows(agentic_client):
    resp = agentic_client.get("/robots.txt", base_url="https://untrusted.example")
    assert resp.status_code == 200
    assert resp.mimetype == "text/plain"
    assert resp.content_type.lower() == "text/plain; charset=utf-8"
    assert "untrusted.example" not in resp.text
    assert "Set-Cookie" not in resp.headers
    assert "Cookie" not in resp.headers.get("Vary", "")
    assert resp.headers["Cache-Control"] == "public, max-age=3600, stale-while-revalidate=86400"

    lines = resp.text.splitlines()
    assert "User-agent: *" in lines
    assert "Allow: /" in lines
    assert "Allow: /static/" in lines
    assert "Allow: /widget.js" in lines
    assert "Allow: /.well-known/security.txt" in lines
    assert f"Content-Signal: {CONTENT_SIGNAL_VALUE}" in lines
    assert f"Sitemap: {ORIGIN}/sitemap.xml" in lines

    for crawler in (*AI_SEARCH_CRAWLERS, *AI_TRAINING_CRAWLERS):
        assert f"User-agent: {crawler}" in lines

    # Every group must repeat Content-Signal, explicit allows, and private disallows per RFC 9309.
    assert lines.count(f"Content-Signal: {CONTENT_SIGNAL_VALUE}") == 3
    assert lines.count("Allow: /widget.js") == 3
    assert lines.count("Allow: /.well-known/security.txt") == 3
    for prefix in NON_INDEXABLE_PREFIXES:
        assert lines.count(f"Disallow: {prefix}") == 3
    assert lines.count("Disallow: /privacy?tenant=") == 3


def test_sitemap_xml_has_real_iso_lastmod_and_comparison_pages(agentic_client):
    resp = agentic_client.get("/sitemap.xml?tenant=EXAMPLE", base_url="https://untrusted.example")
    assert resp.status_code == 200
    assert resp.mimetype == "application/xml"
    assert "Set-Cookie" not in resp.headers
    assert "Cookie" not in resp.headers.get("Vary", "")
    assert resp.headers["Cache-Control"] == "public, max-age=3600, stale-while-revalidate=86400"
    assert "untrusted.example" not in resp.text
    assert "EXAMPLE" not in resp.text

    tree = ElementTree.fromstring(resp.data)
    urls = tree.findall("{*}url")
    assert urls
    locs = []
    for url_el in urls:
        loc = url_el.findtext("{*}loc")
        lastmod = url_el.findtext("{*}lastmod")
        assert loc and loc.startswith(ORIGIN)
        assert lastmod and ISO_DATE_RE.fullmatch(lastmod)
        assert url_el.find("{*}changefreq") is None
        assert url_el.find("{*}priority") is None
        locs.append(loc)

    for comp_path in get_comparison_pages():
        assert ORIGIN + comp_path in locs


def test_llms_txt_and_llms_full_txt_reflect_live_catalog_without_stale_prices(agentic_client, monkeypatch):
    monkeypatch.setenv("V7_VAT_REGISTERED", "false")
    monkeypatch.setitem(PLANS["starter"], "monthly_pence", 10900)

    for path in ("/llms.txt", "/llms-full.txt"):
        resp = agentic_client.get(path, base_url="https://untrusted.example")
        assert resp.status_code == 200
        assert resp.mimetype == "text/plain"
        assert resp.content_type.lower() == "text/plain; charset=utf-8"
        assert "untrusted.example" not in resp.text
        assert "Set-Cookie" not in resp.headers
        assert "Cookie" not in resp.headers.get("Vary", "")
        assert resp.headers["Cache-Control"] == "public, max-age=3600, stale-while-revalidate=86400"
        assert resp.text.startswith("# Vertex Seven (V7 Agents)")
        assert "£109/month" in resp.text
        assert "£199/month" in resp.text
        assert "£349/month" in resp.text
        for pack in PUBLIC_AI_TOPUP_PENCE:
            assert f"£{pack // 100}" in resp.text

    llms_resp = agentic_client.get("/llms.txt")
    assert len(llms_resp.text) >= 50
    assert f"[Home]({ORIGIN}/)" in llms_resp.text
    assert f"[V7 Agents Pricing]({ORIGIN}/pricing)" in llms_resp.text
    for slug in SOLUTIONS:
        assert f"({ORIGIN}/solutions/{slug})" in llms_resp.text
    for res_path in RESOURCE_PAGES:
        assert f"({ORIGIN}{res_path})" in llms_resp.text
    for comp_path in get_comparison_pages():
        assert f"({ORIGIN}{comp_path})" in llms_resp.text

    full_resp = agentic_client.get("/llms-full.txt")
    assert len(full_resp.text) > len(llms_resp.text)
    assert "### What is V7 Agents and who provides it?" in full_resp.text


def test_security_txt_is_rfc_9116_compliant(agentic_client):
    resp = agentic_client.get("/.well-known/security.txt", base_url="https://untrusted.example")
    assert resp.status_code == 200
    assert resp.mimetype == "text/plain"
    assert resp.content_type.lower() == "text/plain; charset=utf-8"
    assert resp.headers["X-Robots-Tag"] == "noindex, nofollow"
    assert "Set-Cookie" not in resp.headers
    assert "Cookie" not in resp.headers.get("Vary", "")
    assert resp.headers["Cache-Control"] == "public, max-age=3600, stale-while-revalidate=86400"
    assert "untrusted.example" not in resp.text
    assert "Contact: mailto:security@vertex-seven.com" in resp.text
    assert "Contact: mailto:info@vertex-seven.com" in resp.text
    assert f"Canonical: {ORIGIN}/.well-known/security.txt" in resp.text
    assert "Preferred-Languages: en" in resp.text

    match = re.search(r"^Expires: (\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z)$", resp.text, re.M)
    assert match is not None
    expires = datetime.fromisoformat(match.group(1).replace("Z", "+00:00"))
    delta_days = (expires - datetime.now(timezone.utc)).days
    assert 350 <= delta_days <= 370


def test_indexnow_key_route_requires_exact_configured_key(agentic_client, monkeypatch):
    custom_key = "a1b2c3d4e5f60718293a4b5c6d7e8f90"
    monkeypatch.setenv("V7_INDEXNOW_KEY", "legacy-12345")
    monkeypatch.setenv("INDEXNOW_KEY", custom_key)

    resp = agentic_client.get(f"/{custom_key}.txt")
    assert resp.status_code == 200
    assert resp.mimetype == "text/plain"
    assert resp.text == custom_key
    assert "public" not in resp.headers.get("Cache-Control", "").lower()

    assert agentic_client.get("/wrongkey12345678.txt").status_code == 404

    assert agentic_client.get("/legacy-12345.txt").status_code == 404
    assert agentic_client.get("/%C3%A9.txt").status_code == 404
    assert agentic_client.get(f"/{custom_key.upper()}.txt").status_code == 404
    assert agentic_client.get(f"/nested/{custom_key}.txt").status_code == 404
    monkeypatch.setenv("INDEXNOW_KEY", "invalid/")
    assert agentic_client.get(f"/{custom_key}.txt").status_code == 404
    monkeypatch.delenv("INDEXNOW_KEY")
    assert agentic_client.get("/legacy-12345.txt").text == "legacy-12345"
    monkeypatch.delenv("V7_INDEXNOW_KEY")
    assert active_indexnow_key(ORIGIN) == ""
    assert agentic_client.get("/legacy-12345.txt").status_code == 404


def test_optional_webmaster_meta_in_homepage_head(agentic_client, monkeypatch):
    for name in ("BING_SITE_VERIFICATION", "YANDEX_VERIFICATION"):
        monkeypatch.delenv(name, raising=False)
    html = agentic_client.get("/").text.split("</head>", 1)[0]
    assert "msvalidate.01" not in html and "yandex-verification" not in html
    monkeypatch.setenv("BING_SITE_VERIFICATION", 'bing"unsafe')
    monkeypatch.setenv("YANDEX_VERIFICATION", "yandex-id")
    html = agentic_client.get("/").text.split("</head>", 1)[0]
    assert '<meta name="msvalidate.01" content="bing&#34;unsafe">' in html
    assert '<meta name="yandex-verification" content="yandex-id">' in html


def test_public_crawlers_use_existing_robots_policy(agentic_client):
    response = agentic_client.get("/robots.txt")
    parser = RobotFileParser()
    parser.parse(response.text.splitlines())
    for crawler in ("Bingbot", "DuckDuckBot", "YandexBot", "Applebot"):
        assert parser.can_fetch(crawler, ORIGIN + "/")
        assert parser.can_fetch(crawler, ORIGIN + "/sitemap.xml")
    assert "Disallow: /console" in response.text
    assert parser.site_maps() == [ORIGIN + "/sitemap.xml"]
    assert agentic_client.get("/sitemap.xml").status_code == 200


def test_static_caching_strips_session_cookie_and_sets_immutable_headers(agentic_client):
    versioned = agentic_client.get("/static/css/home.css?v=20261210dark3")
    assert versioned.status_code == 200
    assert "Set-Cookie" not in versioned.headers
    assert versioned.headers["Cache-Control"] == "public, max-age=31536000, immutable"

    unversioned = agentic_client.get("/static/js/webmcp.js")
    assert unversioned.status_code == 200
    assert "Set-Cookie" not in unversioned.headers
    assert unversioned.headers["Cache-Control"] == "public, max-age=86400, stale-while-revalidate=604800"
    assert "navigator.modelContext" in unversioned.text
    assert "document.modelContext" in unversioned.text
    assert "v7_get_plans" in unversioned.text
    assert "v7_list_pages" in unversioned.text
    assert "v7_navigate_to_contact" in unversioned.text

    font = agentic_client.get("/static/fonts/bricolage-grotesque-latin-wght-normal.woff2")
    assert font.status_code == 200
    assert "Set-Cookie" not in font.headers
    assert font.headers["Cache-Control"] == "public, max-age=31536000, immutable"
    assert font.mimetype == "font/woff2"


def test_public_html_headers_content_signal_link_and_clean_permissions_policy(agentic_client):
    for path in ("/", "/pricing", "/about", "/solutions/website-chatbot"):
        resp = agentic_client.get(path)
        assert resp.status_code == 200
        assert resp.headers["Content-Signal"] == CONTENT_SIGNAL_VALUE
        assert LLMS_LINK_HEADER in resp.headers.getlist("Link")
        pp = resp.headers["Permissions-Policy"]
        assert pp == "camera=(), geolocation=(), microphone=()"
        for deprecated in ("interest-cohort", "ambient-light-sensor", "document-domain", "battery"):
            assert deprecated not in pp
        assert "frame-ancestors 'self'" in resp.headers["Content-Security-Policy"]

    # Indexable /contact advertises public discovery signals while staying uncached due to CSRF session cookie.
    contact = agentic_client.get("/contact")
    assert contact.status_code == 200
    assert "X-Robots-Tag" not in contact.headers
    assert contact.headers["Content-Signal"] == CONTENT_SIGNAL_VALUE
    assert LLMS_LINK_HEADER in contact.headers.getlist("Link")
    assert "Set-Cookie" in contact.headers
    assert "public" not in contact.headers.get("Cache-Control", "").lower()

    # Non-indexable /contact?sent=1 must NOT advertise public Content-Signal or llms.txt Link.
    contact_sent = agentic_client.get("/contact?sent=1")
    assert contact_sent.status_code == 200
    assert contact_sent.headers["X-Robots-Tag"] == "noindex, nofollow"
    assert "Content-Signal" not in contact_sent.headers
    assert not any("/llms.txt" in item for item in contact_sent.headers.getlist("Link"))


@pytest.mark.parametrize(
    ("source", "expected_location"),
    [
        ("/pricing/", "/pricing"),
        ("/about/", "/about"),
        ("/faqs/", "/faqs"),
        ("/solutions/website-chatbot/", "/solutions/website-chatbot"),
        ("/integrations/", "/integrations"),
        ("/pricing/?utm_source=test", "/pricing?utm_source=test"),
    ],
)
def test_trailing_slash_301_canonical_redirects_without_breaking_root_or_console(agentic_client, source, expected_location):
    resp = agentic_client.get(source, base_url="https://untrusted.example")
    assert resp.status_code == 301
    assert resp.headers["Location"] == expected_location
    assert "untrusted.example" not in resp.headers["Location"]

    assert agentic_client.get("/").status_code == 200
    assert agentic_client.get("/console/").status_code != 301
    assert agentic_client.get("/solutions/missing/").status_code == 404


def test_compare_routes_render_all_comparison_pages_and_404_unknown(agentic_client):
    pages = get_comparison_pages()
    assert pages, "Expected comparison pages from service.public_comparison_content"
    for path, page in pages.items():
        resp = agentic_client.get(path, base_url="https://untrusted.example")
        assert resp.status_code == 200
        assert page["h1"] in resp.text
        assert f'href="{ORIGIN}{path}"' in resp.text
        assert "untrusted.example" not in resp.text
        assert resp.headers["Content-Signal"] == CONTENT_SIGNAL_VALUE

        # Trailing slash on comparison page redirects 301.
        redir = agentic_client.get(path + "/")
        assert redir.status_code == 301
        assert redir.headers["Location"] == path

    assert agentic_client.get("/compare/does-not-exist").status_code == 404


def test_contact_prefill_is_strictly_allowlisted(agentic_client):
    assert "demo" in build_contact_prefill("demo", None).lower()
    assert "Business plan" in build_contact_prefill("whatsapp", "business")
    assert "Scale plan" in build_contact_prefill(None, "scale")
    assert build_contact_prefill("<script>alert(1)</script>", "enterprise") == ""

    # Route never reflects arbitrary query values into response HTML.
    resp = agentic_client.get("/contact?topic=INJECTED_PAYLOAD&plan=UNKNOWN_PLAN")
    assert resp.status_code == 200
    assert "INJECTED_PAYLOAD" not in resp.text
    assert "UNKNOWN_PLAN" not in resp.text


def test_v7_build_page_graph_has_zero_dangling_ids_and_no_forbidden_types(agentic_client):
    assert "v7_build_page_graph" in agentic_client.application.jinja_env.globals

    graph_doc = v7_build_page_graph(
        site_origin=ORIGIN,
        canonical_url=ORIGIN + "/pricing",
        page_type="CollectionPage",
        title="V7 Agents Pricing | Vertex Seven",
        description="Compare V7 Agents plans and prepaid AI credit.",
        breadcrumbs=[("Home", ORIGIN + "/"), ("Pricing", ORIGIN + "/pricing")],
        include_product=True,
        subscription_plans=public_plans(),
        subscription_vat_percent=0,
        service_name="V7 Agents Website & WhatsApp Assistant",
    )
    assert graph_doc["@context"] == "https://schema.org"
    nodes = graph_doc["@graph"]
    defined_ids = {node["@id"] for node in nodes if "@id" in node}
    # Also include nested defined @ids (e.g. logo ImageObject).
    def _collect_defined_and_refs(obj, defined, refs):
        if isinstance(obj, dict):
            if "@id" in obj:
                if len(obj) == 1:
                    refs.add(obj["@id"])
                else:
                    defined.add(obj["@id"])
            for v in obj.values():
                _collect_defined_and_refs(v, defined, refs)
        elif isinstance(obj, list):
            for item in obj:
                _collect_defined_and_refs(item, defined, refs)

    all_defined: set[str] = set()
    all_refs: set[str] = set()
    _collect_defined_and_refs(nodes, all_defined, all_refs)
    assert all_refs <= all_defined, f"Dangling @id refs: {all_refs - all_defined}"
    assert all_defined >= defined_ids

    types = {node.get("@type") for node in nodes}
    assert {"Organization", "WebSite", "SoftwareApplication", "CollectionPage", "BreadcrumbList", "Service", "Product"} <= types
    assert "HowTo" not in types
    assert "FAQPage" not in types

    serialized = json.dumps(graph_doc)
    for forbidden in ("aggregateRating", "reviewRating", "ratingValue"):
        assert forbidden not in serialized

    # Disallowed page_type falls back cleanly to WebPage.
    fallback = v7_build_page_graph(
        site_origin=ORIGIN,
        canonical_url=ORIGIN + "/about",
        page_type="HowTo",
        title="About Vertex Seven",
    )
    assert any(node.get("@type") == "WebPage" for node in fallback["@graph"])
    assert all(node.get("@type") != "HowTo" for node in fallback["@graph"])

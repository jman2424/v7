"""Technical SEO, agentic discovery, Schema.org @graph, and contact prefill helpers."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import re
from typing import Any

from service.plan_catalog import (
    VAT_PERCENT,
    public_ai_credit_prices,
    public_plans,
    vat_percent,
)
from service.public_brand_content import ABOUT, SETUP_GUIDE
from service.public_buying_content import BUYING_GUIDE, public_pricing
from service.public_faq_content import public_faq
from service.public_resource_content import RESOURCE_PAGES
from service.public_site_content import SOLUTIONS

REPO_ROOT = Path(__file__).resolve().parents[1]

CONTENT_SIGNAL_VALUE = "search=yes, ai-input=yes"
LLMS_LINK_HEADER = '</llms.txt>; rel="alternate"; type="text/plain"'

SOCIAL_PROFILES: dict[str, str] = {
    "Instagram": "https://www.instagram.com/vertex_seven/",
    "TikTok": "https://www.tiktok.com/@vertexseven",
}

AI_SEARCH_CRAWLERS: tuple[str, ...] = (
    "Googlebot",
    "Bingbot",
    "Applebot",
    "OAI-SearchBot",
    "Claude-SearchBot",
    "PerplexityBot",
)

AI_TRAINING_CRAWLERS: tuple[str, ...] = (
    "GPTBot",
    "ClaudeBot",
    "Google-Extended",
)

INDEXNOW_KEY_RE = re.compile(r"^[A-Za-z0-9-]{8,128}$")

ALLOWED_GRAPH_PAGE_TYPES: frozenset[str] = frozenset({
    "WebPage",
    "AboutPage",
    "ContactPage",
    "CollectionPage",
})

CONTACT_TOPIC_PROMPTS: dict[str, str] = {
    "demo": "We would like to request a demo of V7 Agents for our business.",
    "pricing": "We would like to discuss V7 Agents plans, optional setup assistance, and prepaid AI credit.",
    "whatsapp": "We are interested in using V7 Agents with Business WhatsApp and want to check provider setup.",
    "phone": "We would like to learn about Scale and experimental phone calling requirements.",
    "integrations": "We would like to discuss website embedding, enquiry forms, and integration requirements.",
    "security": "We have questions about V7 Agents workspace permissions, data handling, and privacy.",
    "setup": "We would like to discuss onboarding and optional one-time setup assistance.",
    "comparison": "We are comparing V7 Agents with our current customer enquiry setup and would like guidance.",
}

CONTACT_PLAN_LABELS: dict[str, str] = {
    "starter": "Starter",
    "business": "Business",
    "scale": "Scale",
}

_STATIC_PUBLIC_REDIRECT_PATHS: tuple[str, ...] = (
    "/about",
    "/faqs",
    "/solutions",
    "/guides",
    "/compare",
    "/guides/getting-started",
    "/pricing",
    "/ai-usage-pricing",
    "/guides/choosing-a-website-chatbot",
    "/contact",
    "/acceptable-use",
    "/terms",
    "/privacy",
    "/cookies",
)

# Verified ISO YYYY-MM-DD revision dates per content source module/template.
# Using explicit revision dates avoids container/checkout mtime resets emitting
# deploy-day timestamps across every URL in /sitemap.xml.
_SOURCE_FILE_LASTMOD: dict[str, str] = {
    "dashboard/templates/home.html": "2026-12-30",
    "dashboard/templates/ai_usage_pricing.html": "2026-12-30",
    "dashboard/templates/hub_index.html": "2026-12-24",
    "dashboard/templates/public_contact.html": "2026-12-24",
    "dashboard/templates/business_application_policy.html": "2026-12-30",
    "dashboard/templates/privacy.html": "2026-12-23",
    "dashboard/templates/platform_privacy.html": "2026-12-23",
    "dashboard/templates/cookies.html": "2026-12-23",
    "service/plan_catalog.py": "2026-12-11",
    "service/ai_budget_rates.py": "2026-12-23",
    "service/business_applications.py": "2026-12-30",
    "service/public_brand_content.py": "2026-12-30",
    "service/public_faq_content.py": "2026-12-30",
    "service/public_buying_content.py": "2026-12-23",
    "service/public_site_content.py": "2026-12-30",
    "service/public_resource_content.py": "2026-12-30",
    "service/public_comparison_content.py": "2026-12-30",
    "routes/privacy_routes.py": "2026-12-23",
    "routes/public_seo_routes.py": "2026-12-24",
}

_PATH_EXPLICIT_LASTMOD: dict[str, str] = {
    "/acceptable-use": "2026-12-30",
    "/terms": "2026-12-23",
    "/contact": "2026-12-24",
    "/solutions": "2026-12-24",
    "/guides": "2026-12-24",
    "/compare": "2026-12-24",
}

DEFAULT_CONTENT_LASTMOD = "2026-12-23"

_PATH_SOURCE_FILES: dict[str, tuple[str, ...]] = {
    "/": ("dashboard/templates/home.html", "service/plan_catalog.py"),
    "/about": ("service/public_brand_content.py", "service/plan_catalog.py"),
    "/faqs": ("service/public_faq_content.py", "service/plan_catalog.py"),
    "/solutions": ("dashboard/templates/hub_index.html", "service/public_site_content.py"),
    "/guides": ("dashboard/templates/hub_index.html", "service/public_brand_content.py", "service/public_buying_content.py", "service/public_resource_content.py"),
    "/compare": ("dashboard/templates/hub_index.html", "service/public_comparison_content.py"),
    "/guides/getting-started": ("service/public_brand_content.py",),
    "/pricing": ("service/public_buying_content.py", "service/plan_catalog.py"),
    "/ai-usage-pricing": (
        "dashboard/templates/ai_usage_pricing.html",
        "service/ai_budget_rates.py",
        "service/plan_catalog.py",
    ),
    "/guides/choosing-a-website-chatbot": ("service/public_buying_content.py",),
    "/contact": ("dashboard/templates/public_contact.html", "routes/public_seo_routes.py"),
    "/acceptable-use": ("dashboard/templates/business_application_policy.html", "service/business_applications.py"),
    "/terms": ("dashboard/templates/business_application_policy.html", "service/plan_catalog.py"),
    "/privacy": ("dashboard/templates/platform_privacy.html", "dashboard/templates/privacy.html", "routes/privacy_routes.py"),
    "/cookies": ("dashboard/templates/cookies.html",),
}


def get_comparison_pages() -> dict[str, dict[str, Any]]:
    """Defensively load comparison pages from service.public_comparison_content if present."""
    try:
        from service import public_comparison_content  # type: ignore[import-not-found]
    except ImportError:
        return {}

    builder = getattr(public_comparison_content, "public_comparisons", None)
    raw = builder() if callable(builder) else getattr(public_comparison_content, "COMPARISON_PAGES", None)
    if not isinstance(raw, dict):
        return {}

    normalized: dict[str, dict[str, Any]] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not isinstance(value, dict):
            continue
        clean_key = key.strip()
        if not clean_key:
            continue
        path = clean_key if clean_key.startswith("/") else "/compare/" + clean_key.lstrip("/")
        normalized[path] = value
    return normalized


def public_canonical_redirect_paths() -> frozenset[str]:
    """Return exact public paths (without trailing slash) eligible for 301 canonical redirects."""
    paths = list(_STATIC_PUBLIC_REDIRECT_PATHS)
    paths.extend("/solutions/" + slug for slug in SOLUTIONS)
    paths.extend(RESOURCE_PAGES.keys())
    paths.extend(get_comparison_pages().keys())
    return frozenset(paths)


def lastmod_for_path(path: str) -> str:
    """Return a deterministic ISO YYYY-MM-DD modification date for a public route.

    Uses verified content revision dates per route/source module rather than
    date.today() or volatile container checkout mtimes.
    """
    if path in _PATH_EXPLICIT_LASTMOD:
        return _PATH_EXPLICIT_LASTMOD[path]

    candidates: tuple[str, ...]
    if path in _PATH_SOURCE_FILES:
        candidates = _PATH_SOURCE_FILES[path]
    elif path.startswith("/solutions/"):
        candidates = ("service/public_site_content.py",)
    elif path in RESOURCE_PAGES:
        candidates = ("service/public_resource_content.py",)
    elif path.startswith("/compare/"):
        candidates = ("service/public_comparison_content.py", "service/plan_catalog.py")
    else:
        candidates = ("routes/public_seo_routes.py",)

    dates = [
        _SOURCE_FILE_LASTMOD[rel]
        for rel in candidates
        if rel in _SOURCE_FILE_LASTMOD
    ]
    if dates:
        return max(dates)
    return DEFAULT_CONTENT_LASTMOD


def sitemap_paths() -> list[str]:
    """Return canonical public URL paths for /sitemap.xml in stable order."""
    paths: list[str] = [
        "/",
        "/about",
        "/faqs",
        "/solutions",
        "/guides",
        "/compare",
        "/guides/getting-started",
        "/pricing",
        "/ai-usage-pricing",
        "/guides/choosing-a-website-chatbot",
    ]
    paths.extend("/solutions/" + slug for slug in SOLUTIONS)
    paths.extend(RESOURCE_PAGES.keys())
    for comp_path in get_comparison_pages():
        if comp_path not in paths:
            paths.append(comp_path)
    paths.extend(("/contact", "/privacy", "/terms", "/cookies", "/acceptable-use"))
    return paths


def sitemap_entries(site_origin: str) -> list[dict[str, str]]:
    """Build sitemap entries with absolute canonical URLs and real ISO YYYY-MM-DD lastmod dates."""
    origin = site_origin.rstrip("/")
    return [
        {"loc": origin + path, "lastmod": lastmod_for_path(path)}
        for path in sitemap_paths()
    ]


def build_robots_txt(site_origin: str, non_indexable_prefixes: tuple[str, ...]) -> str:
    """Render robots.txt with explicit search/AI crawler allow blocks and Content-Signal."""
    origin = site_origin.rstrip("/")
    private_disallows = ["Disallow: " + path for path in non_indexable_prefixes]
    private_disallows.append("Disallow: /privacy?tenant=")

    def _group(agents: tuple[str, ...]) -> list[str]:
        block = [f"User-agent: {agent}" for agent in agents]
        block.append(f"Content-Signal: {CONTENT_SIGNAL_VALUE}")
        block.append("Allow: /")
        block.append("Allow: /static/")
        block.append("Allow: /widget.js")
        block.append("Allow: /.well-known/security.txt")
        block.extend(private_disallows)
        block.append("")
        return block

    lines: list[str] = []
    lines.extend(_group(("*",)))
    lines.extend(_group(AI_SEARCH_CRAWLERS))
    lines.extend(_group(AI_TRAINING_CRAWLERS))
    lines.append(f"Sitemap: {origin}/sitemap.xml")
    lines.append("")
    return "\n".join(lines)


def build_security_txt(site_origin: str, *, now: datetime | None = None) -> str:
    """Render an RFC 9116 compliant /.well-known/security.txt document."""
    origin = site_origin.rstrip("/")
    current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    expires = (current + timedelta(days=365)).strftime("%Y-%m-%dT00:00:00.000Z")
    lines = [
        "Contact: mailto:security@vertex-seven.com",
        "Contact: mailto:info@vertex-seven.com",
        f"Expires: {expires}",
        "Preferred-Languages: en",
        f"Canonical: {origin}/.well-known/security.txt",
        f"Policy: {origin}/security",
        "",
    ]
    return "\n".join(lines)


def active_indexnow_key(_site_origin: str) -> str:
    """Return a valid explicitly configured key; accept the legacy variable."""
    configured = (os.getenv("INDEXNOW_KEY") or os.getenv("V7_INDEXNOW_KEY") or "").strip()
    return configured if INDEXNOW_KEY_RE.fullmatch(configured) else ""


def build_contact_prefill(topic: str | None, plan: str | None) -> str:
    """Return strictly allowlisted prefill text for /contact query parameters."""
    clean_topic = (topic or "").strip().lower()
    clean_plan = (plan or "").strip().lower()
    topic_text = CONTACT_TOPIC_PROMPTS.get(clean_topic, "")
    plan_label = CONTACT_PLAN_LABELS.get(clean_plan, "")
    if topic_text and plan_label:
        return f"{topic_text} Interested in the {plan_label} plan."
    if topic_text:
        return topic_text
    if plan_label:
        return f"We are interested in the V7 Agents {plan_label} plan for our business."
    return ""


def _format_gbp_whole_or_pence(pence: int) -> str:
    if pence % 100 == 0:
        return f"£{pence // 100}"
    return f"£{pence / 100:.2f}"


def _format_plan_summary_lines() -> list[str]:
    plans = public_plans()
    vat = vat_percent()
    lines: list[str] = []
    for plan in plans:
        monthly = _format_gbp_whole_or_pence(int(plan["monthly_pence"]))
        setup = _format_gbp_whole_or_pence(int(plan["setup_pence"]))
        if vat:
            monthly_vat = f"£{int(plan['monthly_pence']) * (100 + vat) / 10000:.2f}"
            price_text = f"{monthly}/month before VAT ({monthly_vat}/month incl. {vat}% VAT)"
            setup_text = f"{setup} optional one-time assistance before VAT"
        else:
            price_text = f"{monthly}/month (no VAT currently added)"
            setup_text = f"{setup} optional one-time assistance"
        status_note = "" if plan.get("purchasable", True) else " [Coming soon]"
        locations_count = int(plan["locations"])
        staff_count = int(plan["staff"])
        locations_label = "location" if locations_count == 1 else "locations"
        staff_label = "staff account" if staff_count == 1 else "staff accounts"
        lines.append(
            f"- **{plan['name']}**{status_note}: {price_text}; {setup_text}; "
            f"channels: {plan['channel_summary']}; up to {locations_count} {locations_label}, "
            f"{staff_count} {staff_label}; {plan['business_number_note']}"
        )
    packs = ", ".join(
        f"{_format_gbp_whole_or_pence(row['credit_pence'])} of credit for {_format_gbp_whole_or_pence(row['total_pence'])}"
        for row in public_ai_credit_prices()
    )
    vat_credit_note = f" (including {vat}% VAT)" if vat else " (no VAT currently added)"
    lines.append(
        f"- **Prepaid AI processing credit**: purchased separately in one-time or optional monthly scheduled packs: {packs}{vat_credit_note}. "
        "You receive the credit amount and pay the listed pack price. Each listed price is higher than the credit received "
        "because it is the complete charge for that pack, including the cost of taking the payment. Every customer pays the same "
        "price whichever card they use, and nothing extra is added at checkout. "
        "Starter and Business include £10 of AI credit each paid month; Scale includes £20. "
        "Unused included credit does not roll over. A 14-day trial includes £1 of free AI credit. "
        "Paid requests pause when balance cannot cover the next call; automatic recharge is off unless explicitly authorised and available."
    )
    return lines


def build_llms_txt(site_origin: str) -> str:
    """Build dynamic, factual /llms.txt following llmstxt.org conventions."""
    origin = site_origin.rstrip("/")
    pricing = public_pricing()
    faq = public_faq()
    comparisons = get_comparison_pages()

    lines: list[str] = [
        "# Vertex Seven (V7 Agents)",
        "",
        (
            "> Vertex Seven provides V7 Agents, a configurable AI sales and customer-enquiry "
            "assistant platform for UK businesses, offering website chat, email, Business WhatsApp, "
            f"and experimental phone calling. Official website: {origin}/"
        ),
        "",
        (
            "Vertex Seven operates online and serves businesses across the United Kingdom without "
            "in-person customer appointments. V7 Agents is the product; Vertex Seven is the brand. "
            "Subscriptions are billed monthly in GBP with optional one-time setup assistance. "
            "Each paid month includes AI credit, a 14-day trial after approval includes £1 of free AI credit, "
            "and extra prepaid AI processing credit can be bought (no fixed message allowance and no "
            "automatic overage invoices)."
        ),
        "",
        "## Core Pages",
        "",
        f"- [Home]({origin}/): Product overview, live plan comparison, setup steps, and FAQs.",
        f"- [About Vertex Seven]({origin}/about): {ABOUT['description']}",
        f"- [V7 Agents Pricing]({origin}/pricing): {pricing['description']}",
        (
            f"- [AI Budget Usage Rates]({origin}/ai-usage-pricing): "
            "Published V7 AI processing rates in GBP, prepaid credit balances, and spending controls."
        ),
        f"- [V7 Agents FAQs]({origin}/faqs): {faq['description']}",
        f"- [Setup Guide]({origin}/guides/getting-started): {SETUP_GUIDE['description']}",
        (
            f"- [Website Chatbot Buying Guide]({origin}/guides/choosing-a-website-chatbot): "
            f"{BUYING_GUIDE['description']}"
        ),
        "",
        "## Solutions",
        "",
        f"- [All V7 Agents Solutions]({origin}/solutions): Overview of all website chatbot, sales, support, lead generation, and branded widget solutions.",
    ]
    for slug, page in SOLUTIONS.items():
        lines.append(f"- [{page['label']}]({origin}/solutions/{slug}): {page['description']}")

    lines.extend([
        "",
        "## Guides & Resources",
        "",
        f"- [All V7 Agents Guides]({origin}/guides): Setup, buying, knowledge, use-case, and website installation guides.",
    ])
    for path, page in RESOURCE_PAGES.items():
        lines.append(f"- [{page['label']}]({origin}{path}): {page['description']}")

    if comparisons:
        lines.extend([
            "",
            "## Comparisons",
            "",
            f"- [All V7 Agents Comparisons]({origin}/compare): Side-by-side comparisons of V7 Agents against live chat, generic chatbots, and contact forms.",
        ])
        for path, comp_page in comparisons.items():
            label = str(comp_page.get("label") or comp_page.get("title") or path)
            desc = str(comp_page.get("description") or "")
            lines.append(f"- [{label}]({origin}{path}): {desc}")

    lines.extend(["", "## Current Plans (GBP)", ""])
    lines.extend(_format_plan_summary_lines())

    lines.extend([
        "",
        "## Optional",
        "",
        f"- [Full Public Documentation (Markdown)]({origin}/llms-full.txt): Complete public product reference, pricing, FAQs, guides, and solutions.",
        f"- [Contact & Demo Enquiries]({origin}/contact): Send a business enquiry without creating an account.",
        f"- [Terms of Service]({origin}/terms): Application, subscription, cancellation, refund, and data import terms.",
        f"- [Acceptable Use Policy]({origin}/acceptable-use): Permitted business activities and review policy.",
        f"- [Privacy Notice]({origin}/privacy): Platform privacy and data handling notice.",
        f"- [Cookie Notice]({origin}/cookies): Session and optional analytics cookie information.",
        "",
    ])
    return "\n".join(lines)


def _render_solution_markdown(origin: str, path: str, page: dict[str, Any]) -> list[str]:
    lines: list[str] = [
        f"## {page.get('h1') or page.get('label') or path}",
        "",
        f"URL: {origin}{path}",
        "",
    ]
    quick_answer = page.get("quick_answer")
    if isinstance(quick_answer, str) and quick_answer.strip():
        lines.append(f"> **Quick answer:** {quick_answer.strip()}")
        lines.append("")
    intro = page.get("intro")
    if isinstance(intro, str) and intro.strip():
        lines.append(intro.strip())
        lines.append("")
    audience = page.get("audience")
    if isinstance(audience, str) and audience.strip():
        lines.append(f"**Audience:** {audience.strip()}")
        lines.append("")

    comparison_rows = page.get("comparison_rows")
    if isinstance(comparison_rows, list) and comparison_rows:
        alt_label = str(page.get("alternative_label") or "Alternative")
        lines.append(f"| Dimension | V7 Agents | {alt_label} |")
        lines.append("| --- | --- | --- |")
        for row in comparison_rows:
            if not isinstance(row, dict):
                continue
            dim = str(row.get("dimension", "")).replace("|", "\\|")
            v7_val = str(row.get("v7", "")).replace("|", "\\|")
            alt_val = str(row.get("alternative", "")).replace("|", "\\|")
            lines.append(f"| {dim} | {v7_val} | {alt_val} |")
        lines.append("")

    for section in page.get("sections", []):
        if not isinstance(section, dict):
            continue
        heading = str(section.get("heading", "")).strip()
        if heading:
            lines.append(f"### {heading}")
            lines.append("")
        for para in section.get("paragraphs", []):
            text = str(para).strip()
            if text:
                lines.append(text)
                lines.append("")

    steps = page.get("steps", [])
    if isinstance(steps, list) and steps:
        lines.append("### Steps")
        lines.append("")
        for idx, step in enumerate(steps, start=1):
            if not isinstance(step, dict):
                continue
            st_title = str(step.get("title", "")).strip()
            st_desc = str(step.get("description", "")).strip()
            lines.append(f"{idx}. **{st_title}:** {st_desc}")
        lines.append("")

    caution = page.get("caution")
    if isinstance(caution, str) and caution.strip():
        lines.append(f"**Important limits:** {caution.strip()}")
        lines.append("")
    return lines


def build_llms_full_txt(site_origin: str) -> str:
    """Build complete dynamic Markdown documentation at /llms-full.txt."""
    origin = site_origin.rstrip("/")
    lines: list[str] = [
        "# Vertex Seven (V7 Agents) — Complete Public Reference",
        "",
        (
            "> Complete factual product, pricing, setup, solution, resource, and FAQ reference for "
            f"Vertex Seven's V7 Agents platform ({origin}/). Built dynamically from live pricing and "
            "public documentation with no tenant data."
        ),
        "",
        "## Live Plan Catalogue (GBP)",
        "",
    ]
    lines.extend(_format_plan_summary_lines())
    lines.append("")

    core_pages: list[tuple[str, dict[str, Any]]] = [
        ("/about", dict(ABOUT)),
        ("/pricing", dict(public_pricing())),
        ("/guides/getting-started", dict(SETUP_GUIDE)),
        ("/guides/choosing-a-website-chatbot", dict(BUYING_GUIDE)),
        ("/faqs", dict(public_faq())),
    ]
    for path, page in core_pages:
        lines.extend(_render_solution_markdown(origin, path, page))

    for slug, sol_page in SOLUTIONS.items():
        lines.extend(_render_solution_markdown(origin, f"/solutions/{slug}", dict(sol_page)))

    for path, res_page in RESOURCE_PAGES.items():
        lines.extend(_render_solution_markdown(origin, path, dict(res_page)))

    for path, comp_page in get_comparison_pages().items():
        lines.extend(_render_solution_markdown(origin, path, comp_page))

    return "\n".join(lines)


def _build_product_node(
    origin: str,
    plans: list[dict[str, Any]],
    vat: int,
) -> dict[str, Any]:
    offers: list[dict[str, Any]] = []
    for plan in plans:
        monthly_pence = int(plan["monthly_pence"])
        setup_pence = int(plan["setup_pence"])
        if vat:
            monthly_vat = f"{monthly_pence * (100 + vat) / 10000:.2f}"
            setup_vat = f"{setup_pence * (100 + vat) / 10000:.2f}"
            tax_description = (
                f" before VAT. Monthly price including {vat}% VAT £{monthly_vat}; "
                f"optional assistance including VAT £{setup_vat}, where VAT applies."
            )
        else:
            tax_description = ". No VAT is added to these prices."
        offers.append({
            "@type": "Offer",
            "url": origin + "/#pricing",
            "name": "V7 Agents " + str(plan["name"]),
            "availability": (
                "https://schema.org/OnlineOnly"
                if plan.get("purchasable", True)
                else "https://schema.org/OutOfStock"
            ),
            "description": (
                f"{plan['name']} monthly subscription. Channels: {plan['channel_summary']}. "
                f"Separate optional one-time assistance £{setup_pence / 100:.0f}{tax_description} "
                "WhatsApp numbers and separate provider charges are not included. "
                f"Includes £{int(plan.get('included_ai_credit_pence') or 0) / 100:.0f} of AI credit each paid month, "
                "shared across website and WhatsApp; paid AI pauses without available credit. "
                "Automatic recharge is off unless explicitly authorised and available."
            ),
            "priceSpecification": {
                "@type": "UnitPriceSpecification",
                "price": f"{monthly_pence / 100:.2f}",
                "priceCurrency": "GBP",
                "unitCode": "MON",
                "unitText": "month",
                "valueAddedTaxIncluded": False,
            },
            "seller": {"@id": origin + "/#organization"},
        })

    tax_summary = (
        "Prices are before VAT, where applicable; totals including VAT are also displayed. "
        if vat
        else "No VAT is added to these prices. "
    )
    return {
        "@type": "Product",
        "@id": origin + "/#monthly-plan",
        "name": "V7 Agents monthly subscription plans",
        "description": (
            "Starter, Business and Scale monthly plans for a business-aware AI sales agent. "
            "Website chat and WhatsApp are in every plan; Business adds email; Scale adds "
            "experimental phone calling. Each plan includes AI credit each paid month, and a "
            "14-day trial after approval includes £1 of free AI credit. Each plan has a separate "
            "optional one-time assistance fee. Messages are limited by available AI credit rather than a fixed cap. "
            + tax_summary
            + "WhatsApp requires a configured provider connection and your own business phone "
            "number (as does experimental phone calling). Phone numbers and separate provider "
            "charges are not included."
        ),
        "url": origin + "/#pricing",
        "image": origin + "/static/img/vertex-seven-banner.png",
        "brand": {"@type": "Brand", "name": "Vertex Seven"},
        "offers": offers,
    }


def v7_build_page_graph(
    *,
    site_origin: str,
    canonical_url: str,
    page_type: str = "WebPage",
    title: str = "",
    description: str = "",
    breadcrumbs: list[tuple[str, str]] | None = None,
    include_product: bool = False,
    subscription_plans: list[dict[str, Any]] | None = None,
    subscription_vat_percent: int | None = None,
    service_name: str | None = None,
    service_description: str | None = None,
    date_modified: str | None = None,
    collection_items: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Build a unified, self-contained Schema.org JSON-LD @graph with zero dangling @ids."""
    origin = site_origin.rstrip("/")
    resolved_page_type = page_type if page_type in ALLOWED_GRAPH_PAGE_TYPES else "WebPage"
    org_id = origin + "/#organization"
    logo_id = origin + "/#logo"
    website_id = origin + "/#website"
    app_id = origin + "/#v7-agents"
    webpage_id = canonical_url + "#webpage"
    breadcrumb_id = canonical_url + "#breadcrumb"

    path_part = canonical_url[len(origin):] if canonical_url.startswith(origin) else "/"
    if not path_part:
        path_part = "/"
    modified = date_modified or lastmod_for_path(path_part)

    organization_node: dict[str, Any] = {
        "@type": "Organization",
        "@id": org_id,
        "name": "Vertex Seven",
        "url": origin + "/",
        "sameAs": list(SOCIAL_PROFILES.values()),
        "description": (
            "Vertex Seven provides V7 Agents, a configurable AI sales assistant platform "
            "for business websites."
        ),
        "logo": {
            "@type": "ImageObject",
            "@id": logo_id,
            "url": origin + "/static/img/favicon-192.png",
            "contentUrl": origin + "/static/img/favicon-192.png",
            "width": 192,
            "height": 192,
            "caption": "Vertex Seven",
        },
        "contactPoint": {
            "@type": "ContactPoint",
            "contactType": "customer support",
            "email": "info@vertex-seven.com",
            "url": origin + "/contact",
            "areaServed": "GB",
            "availableLanguage": "en",
        },
    }

    website_node: dict[str, Any] = {
        "@type": "WebSite",
        "@id": website_id,
        "name": "Vertex Seven",
        "alternateName": ["V7 Agents by Vertex Seven", "vertex-seven.com"],
        "url": origin + "/",
        "publisher": {"@id": org_id},
        "inLanguage": "en",
    }

    software_node: dict[str, Any] = {
        "@type": "SoftwareApplication",
        "@id": app_id,
        "name": "V7 Agents",
        "applicationCategory": "BusinessApplication",
        "operatingSystem": "Web browser",
        "url": origin + "/",
        "description": (
            "A configurable AI sales assistant with business knowledge, a branded website "
            "chat widget and a management workspace."
        ),
        "publisher": {"@id": org_id},
    }

    webpage_node: dict[str, Any] = {
        "@type": resolved_page_type,
        "@id": webpage_id,
        "url": canonical_url,
        "name": title or "Vertex Seven",
        "description": description or organization_node["description"],
        "inLanguage": "en",
        "isPartOf": {"@id": website_id},
        "about": {"@id": app_id},
        "publisher": {"@id": org_id},
        "dateModified": modified,
    }

    graph: list[dict[str, Any]] = [
        organization_node,
        software_node,
        website_node,
        webpage_node,
    ]

    if breadcrumbs:
        webpage_node["breadcrumb"] = {"@id": breadcrumb_id}
        graph.append({
            "@type": "BreadcrumbList",
            "@id": breadcrumb_id,
            "itemListElement": [
                {
                    "@type": "ListItem",
                    "position": idx,
                    "name": name,
                    "item": item_url,
                }
                for idx, (name, item_url) in enumerate(breadcrumbs, start=1)
            ],
        })

    if collection_items:
        item_list_id = canonical_url + "#itemlist"
        webpage_node["mainEntity"] = {"@id": item_list_id}
        graph.append({
            "@type": "ItemList",
            "@id": item_list_id,
            "name": webpage_node["name"],
            "numberOfItems": len(collection_items),
            "itemListElement": [
                {
                    "@type": "ListItem",
                    "position": idx,
                    "name": str(item["name"]),
                    "url": str(item["url"]),
                    **({"description": str(item["description"])} if item.get("description") else {}),
                }
                for idx, item in enumerate(collection_items, start=1)
            ],
        })

    if service_name:
        graph.append({
            "@type": "Service",
            "@id": canonical_url + "#service",
            "name": service_name,
            "description": service_description or webpage_node["description"],
            "url": canonical_url,
            "provider": {"@id": org_id},
            "areaServed": {"@type": "Country", "name": "United Kingdom"},
        })

    if include_product:
        plans = subscription_plans if subscription_plans is not None else public_plans()
        vat = vat_percent() if subscription_vat_percent is None else int(subscription_vat_percent)
        graph.append(_build_product_node(origin, plans, vat))

    return {"@context": "https://schema.org", "@graph": graph}

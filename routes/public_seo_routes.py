"""Search discovery for public marketing pages only."""
import hmac
from xml.etree.ElementTree import Element, SubElement, tostring

from flask import Blueprint, Response, abort, current_app, jsonify, render_template, request, send_from_directory, session, redirect

from app.middleware import NON_INDEXABLE_PREFIXES
from service.public_agentic import (
    active_indexnow_key,
    build_contact_prefill,
    build_llms_full_txt,
    build_llms_txt,
    build_robots_txt,
    build_security_txt,
    get_comparison_pages,
    sitemap_entries,
)
from service.public_site_content import SOLUTIONS
from service.public_brand_content import ABOUT, SETUP_GUIDE
from service.public_faq_content import public_faq
from service.public_buying_content import BUYING_GUIDE, public_pricing
from service.public_resource_content import RESOURCE_PAGES
from service.plan_catalog import ai_recharge_price_pence, public_ai_credit_prices, public_plans, vat_percent


bp = Blueprint("public_seo", __name__)


@bp.route('/contact', methods=['GET', 'POST'])
def contact_page():
    import secrets
    from service.account_service import valid_account_email
    from service import business_operations
    tenant = current_app.container.settings.PLATFORM_MARKETING_TENANT
    available = bool(tenant and current_app.container.storage.tenant_exists(tenant))
    session.setdefault('enquiry_request_id', secrets.token_hex(16))
    error = ''
    if request.method == 'POST':
        if not available:
            abort(503)
        request_id = request.form.get('request_id')
        if request_id not in {session.get('enquiry_request_id'), session.get('enquiry_last_request')} or not isinstance(request_id, str):
            abort(400)
        email = request.form.get('email', '').strip().lower()
        name = request.form.get('business_name', '').strip()
        message = request.form.get('message', '').strip()
        if (not valid_account_email(email) or len(email)>254 or not 1<=len(name)<=120
                or not 10<=len(message)<=1800 or '\x00' in name+message):
            error = 'Enter your business name, a valid email and a message of 10–1,800 characters.'
        else:
            try:
                reference = business_operations.request_support(tenant, email, 'demo', name+'\n'+message, request_id)
                session['enquiry_receipt'] = reference
                session['enquiry_last_request'] = request_id
                session.pop('enquiry_request_id', None)
                return redirect('/contact?sent=1', code=303)
            except ValueError:
                error = 'Your request could not be saved. Check your details or email info@vertex-seven.com.'
    reference = session.get('enquiry_receipt') if request.args.get('sent') == '1' else None
    prefill_message = '' if request.form.get('message') else build_contact_prefill(
        request.args.get('topic'), request.args.get('plan')
    )
    response = current_app.make_response(render_template(
        'public_contact.html',
        available=available,
        error=error,
        reference=reference,
        prefill_message=prefill_message,
        site_origin=_site_origin(),
    ))
    status_code = 400 if error else 200
    if request.args.get('sent') == '1' or status_code >= 400:
        response.headers['X-Robots-Tag'] = 'noindex, nofollow'
    return response, status_code


@bp.post('/marketing/attribution')
def campaign_attribution():
    """Retain only confirmed profile labels after optional analytics consent."""
    import time
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or set(data) != {'source'}:
        abort(400)
    source = data['source']
    if source is None:
        session.pop('profile_campaign', None)
    elif source in ('instagram', 'tiktok') and request.cookies.get('v7_analytics_consent') == 'v1:granted':
        session['profile_campaign'] = {'source': source, 'created': int(time.time())}
    else:
        abort(400)
    return jsonify(ok=True)


def _site_origin():
    # BASE_URL is validated configuration. Do not derive canonical URLs from Host.
    return current_app.container.settings.BASE_URL.rstrip("/")


@bp.get('/acceptable-use')
def acceptable_use_page():
    from service.business_applications import settings
    return render_template('business_application_policy.html', policy=settings(public=True), terms=False,
                           subscription_plans=public_plans(), site_origin=_site_origin())


@bp.get('/terms')
def application_terms_page():
    from service.business_applications import APPLICATION_TERMS_VERSION, settings
    from service.business_sync import TERMS_VERSION
    return render_template('business_application_policy.html', policy=settings(public=True), terms=True,
                           subscription_plans=public_plans(), sync_terms_version=TERMS_VERSION,
                           application_terms_version=APPLICATION_TERMS_VERSION, subscription_vat_percent=vat_percent(),
                           site_origin=_site_origin())


@bp.get("/favicon.ico")
def favicon():
    # A fixed public asset, never a tenant file or a caller-supplied path.
    return send_from_directory(current_app.static_folder, "img/favicon.ico",
                               mimetype="image/vnd.microsoft.icon")


@bp.get("/solutions")
def solutions_hub():
    site_origin = _site_origin()
    items = [
        {
            "name": page["label"],
            "href": "/solutions/" + slug,
            "url": site_origin + "/solutions/" + slug,
            "description": page["description"],
            "audience": page["audience"],
        }
        for slug, page in SOLUTIONS.items()
    ]
    hub = {
        "path": "/solutions",
        "label": "Solutions",
        "title": "AI Chatbot Solutions for UK Businesses | Vertex Seven",
        "description": "Explore V7 Agents AI chatbot solutions for UK websites: sales, support, lead generation, product recommendations, and branded chat widgets.",
        "h1": "AI chatbot solutions for your business",
        "intro": "Every V7 Agents deployment starts from your business knowledge: products, prices, FAQs, branch hours, and policies. Choose the workflow that matches how customers enquire on your website or WhatsApp.",
        "quick_answer": "V7 Agents supports eight core business chatbot workflows—website chat, AI chatbot software, sales assistance, customer support, inbound lead generation, multi-tenant conversational AI, branded chat widgets, and retail product recommendations—all managed from one workspace.",
        "cta_href": "/contact?topic=demo",
        "cta_label": "Request a demo",
    }
    return render_template(
        "hub_index.html",
        hub=hub,
        items=items,
        solutions=SOLUTIONS,
        site_origin=site_origin,
        canonical_url=site_origin + "/solutions",
    )


@bp.get("/guides")
def guides_hub():
    site_origin = _site_origin()
    guide_sources = [
        ("/guides/getting-started", SETUP_GUIDE),
        ("/guides/choosing-a-website-chatbot", BUYING_GUIDE),
    ] + [
        (path, page)
        for path, page in RESOURCE_PAGES.items()
        if path.startswith("/guides/")
    ]
    items = [
        {
            "name": page["label"],
            "href": path,
            "url": site_origin + path,
            "description": page["description"],
            "audience": page["audience"],
        }
        for path, page in guide_sources
    ]
    hub = {
        "path": "/guides",
        "label": "Guides",
        "title": "Website Chatbot Setup & Buying Guides | Vertex Seven",
        "description": "Step-by-step V7 Agents guides for UK businesses: choosing a website chatbot, preparing business knowledge, planning workflows, and installing chat.",
        "h1": "Setup, knowledge and buying guides",
        "intro": "Practical documentation for business owners evaluating, preparing, and launching V7 Agents without writing code. Every guide reflects current platform behaviour and clear capability limits.",
        "quick_answer": "Browse owner-focused guides covering how to choose a website chatbot, prepare managed business knowledge, plan retail or service workflows, and install the V7 chat widget on WordPress, Shopify, Wix, and Squarespace.",
        "cta_href": "/contact?topic=setup",
        "cta_label": "Discuss your setup",
    }
    return render_template(
        "hub_index.html",
        hub=hub,
        items=items,
        solutions=SOLUTIONS,
        site_origin=site_origin,
        canonical_url=site_origin + "/guides",
    )


@bp.get("/compare")
def compare_hub():
    site_origin = _site_origin()
    pages = get_comparison_pages()
    items = [
        {
            "name": page["label"],
            "href": path,
            "url": site_origin + path,
            "description": page["description"],
            "audience": page["audience"],
        }
        for path, page in pages.items()
    ]
    hub = {
        "path": "/compare",
        "label": "Comparisons",
        "title": "Compare V7 Agents With Other Options | Vertex Seven",
        "description": "Side-by-side comparisons of V7 Agents against traditional live chat, generic prompt-wrapper chatbots, and static website contact forms in GBP.",
        "h1": "Compare V7 Agents with alternative approaches",
        "intro": "See how a business-aware AI assistant compares with human-staffed live chat desks, generic single-prompt widgets, and static website contact forms—including where each option fits best.",
        "quick_answer": "Compare V7 Agents against traditional live chat, generic prompt-wrapper chatbots, and static contact forms across staffing effort, out-of-hours coverage, structured knowledge, transparent GBP pricing, and human handoff boundaries.",
        "cta_href": "/contact?topic=comparison",
        "cta_label": "Ask about your setup",
    }
    return render_template(
        "hub_index.html",
        hub=hub,
        items=items,
        solutions=SOLUTIONS,
        comparison_pages=pages,
        site_origin=site_origin,
        canonical_url=site_origin + "/compare",
    )


@bp.get("/solutions/<slug>")
def solution_page(slug):
    if slug not in SOLUTIONS:
        abort(404)
    site_origin = _site_origin()
    return render_template("solution.html", solution=SOLUTIONS[slug],
                           solutions=SOLUTIONS, slug=slug, site_origin=site_origin,
                           canonical_url=site_origin + "/solutions/" + slug)


@bp.get("/robots.txt")
def robots():
    return Response(build_robots_txt(_site_origin(), NON_INDEXABLE_PREFIXES),
                    mimetype="text/plain")


@bp.get("/llms.txt")
def llms_txt():
    return Response(build_llms_txt(_site_origin()), mimetype="text/plain")


@bp.get("/llms-full.txt")
def llms_full_txt():
    return Response(build_llms_full_txt(_site_origin()), mimetype="text/plain")


@bp.get("/.well-known/security.txt")
def security_txt():
    return Response(build_security_txt(_site_origin()), mimetype="text/plain")


@bp.get("/<string:filename>.txt")
def indexnow_key_file(filename):
    key = active_indexnow_key(_site_origin())
    if not key or not hmac.compare_digest(filename.encode(), key.encode()):
        abort(404)
    return Response(key, mimetype="text/plain")


@bp.get("/about")
def about_page():
    site_origin = _site_origin()
    return render_template("solution.html", solution=ABOUT, solutions=SOLUTIONS,
                           slug=None, brand_page=True, site_origin=site_origin,
                           canonical_url=site_origin + "/about")


@bp.get("/sitemap.xml")
def sitemap():
    urlset = Element("urlset", xmlns="http://www.sitemaps.org/schemas/sitemap/0.9")
    for entry in sitemap_entries(_site_origin()):
        url = SubElement(urlset, "url")
        SubElement(url, "loc").text = entry["loc"]
        SubElement(url, "lastmod").text = entry["lastmod"]
    return Response(tostring(urlset, encoding="utf-8", xml_declaration=True),
                    mimetype="application/xml")


@bp.get("/guides/getting-started")
def setup_guide():
    site_origin = _site_origin()
    return render_template("solution.html", solution=SETUP_GUIDE, solutions=SOLUTIONS,
                           slug=None, brand_page=True, site_origin=site_origin,
                           canonical_url=site_origin + "/guides/getting-started")


@bp.get("/faqs")
def faq_page():
    site_origin = _site_origin()
    return render_template("solution.html", solution=public_faq(), solutions=SOLUTIONS,
                           slug=None, brand_page=True, faq_page=True, site_origin=site_origin,
                           canonical_url=site_origin + "/faqs")


@bp.get("/pricing")
def pricing_page():
    from service import referrals

    site_origin = _site_origin()
    return render_template("solution.html", solution=public_pricing(), solutions=SOLUTIONS,
                           slug=None, brand_page=True, pricing_page=True, site_origin=site_origin,
                           subscription_plans=public_plans(), subscription_vat_percent=vat_percent(),
                           ai_credit_prices=public_ai_credit_prices(),
                           referral_offer=referrals.program(current_app.container.settings.BUSINESS_KEY),
                           canonical_url=site_origin + "/pricing")


@bp.get('/ai-usage-pricing')
def ai_usage_pricing_page():
    from service.ai_budget_rates import public_rates
    return render_template('ai_usage_pricing.html',rates=public_rates(), site_origin=_site_origin(),
                           ai_credit_prices=public_ai_credit_prices(),
                           recharge_price_pence=ai_recharge_price_pence(), subscription_vat_percent=vat_percent())


@bp.get("/guides/choosing-a-website-chatbot")
def buying_guide():
    site_origin = _site_origin()
    return render_template("solution.html", solution=BUYING_GUIDE, solutions=SOLUTIONS,
                           slug=None, brand_page=True, site_origin=site_origin,
                           canonical_url=site_origin + "/guides/choosing-a-website-chatbot")


@bp.get('/integrations')
@bp.get('/security')
@bp.get('/guides/business-knowledge')
@bp.get('/guides/business-use-cases')
@bp.get('/guides/install-website-chat')
@bp.get('/guides/install-wordpress')
@bp.get('/guides/install-shopify')
@bp.get('/guides/install-wix')
@bp.get('/guides/install-squarespace')
def resource_page():
    site_origin = _site_origin()
    return render_template('solution.html', solution=RESOURCE_PAGES[request.path],
                           solutions=SOLUTIONS, slug=None, brand_page=True,
                           resource_page=True, site_origin=site_origin,
                           canonical_url=site_origin + request.path)


@bp.get("/compare/<slug>")
def comparison_page(slug):
    pages = get_comparison_pages()
    path = "/compare/" + slug
    if path not in pages:
        abort(404)
    site_origin = _site_origin()
    return render_template(
        "solution.html",
        solution=pages[path],
        solutions=SOLUTIONS,
        comparison_pages=pages,
        slug=None,
        comparison_slug=slug,
        brand_page=True,
        comparison_page=True,
        site_origin=site_origin,
        canonical_url=site_origin + path,
    )

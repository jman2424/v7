"""Request identity, bounded rate limits, CSRF and response protections."""
from __future__ import annotations

import hmac
import json
import math
import secrets
import time
import os
from urllib.parse import urlsplit
from threading import Lock

from flask import abort, g, request, session
from werkzeug.wsgi import get_host

from app.public_analytics import measurement_id_for_request
from service.public_agentic import CONTENT_SIGNAL_VALUE, LLMS_LINK_HEADER


# Operational routes and tenant conversations are not public search content.
NON_INDEXABLE_PREFIXES = (
    "/admin", "/auth", "/billing", "/files", "/analytics", "/__diag", "/console",
    "/mcp", "/oauth", "/api/", "/mode", "/version", "/export_catalog_csv",
    "/catalog_webhook", "/chat_ui", "/chat_api", "/chat/", "/webchat", "/widget",
    "/whatsapp", "/channels/", "/sync/", "/business-applications", "/health", "/ready", "/.well-known/",
)

# Stateless public GET/HEAD endpoints must not mint session cookies or Vary: Cookie.
STATELESS_PUBLIC_EXACT_PATHS = frozenset({
    "/",
    "/about",
    "/faqs",
    "/pricing",
    "/ai-usage-pricing",
    "/integrations",
    "/security",
    "/acceptable-use",
    "/terms",
    "/privacy",
    "/cookies",
    "/solutions",
    "/guides",
    "/compare",
    "/robots.txt",
    "/sitemap.xml",
    "/llms.txt",
    "/llms-full.txt",
    "/.well-known/security.txt",
    "/favicon.ico",
    "/widget.js",
    "/channels/phone/audio",
    "/health",
    "/healthz",
    "/ready",
})

STATELESS_PUBLIC_PREFIXES = (
    "/static/",
    "/solutions/",
    "/guides/",
    "/compare/",
)

PUBLIC_DISCOVERY_CACHE_PATHS = frozenset({
    "/robots.txt",
    "/sitemap.xml",
    "/llms.txt",
    "/llms-full.txt",
    "/.well-known/security.txt",
})


def _is_stateless_public_get() -> bool:
    if request.method not in {"GET", "HEAD"}:
        return False
    path = request.path
    if path in STATELESS_PUBLIC_EXACT_PATHS or path.startswith(STATELESS_PUBLIC_PREFIXES):
        return True
    clean = path.rstrip("/") or "/"
    if clean in STATELESS_PUBLIC_EXACT_PATHS or clean.startswith(STATELESS_PUBLIC_PREFIXES):
        return True
    return request.endpoint == "public_seo.indexnow_key_file"


def install_request_boundaries(app, settings):
    """Reject hostile hosts and cross-origin management writes before parsing data."""
    production = settings.ENVIRONMENT == "production" or os.getenv("RENDER") == "true"
    base = urlsplit(settings.BASE_URL)
    hosts = [base.hostname] if base.hostname else []
    render_host = os.getenv("RENDER_EXTERNAL_HOSTNAME", "").strip()
    allow_render = os.getenv('V7_ALLOW_RENDER_SUBDOMAIN', 'true').strip().lower() == 'true'
    if production and not allow_render and (not base.hostname or base.hostname == render_host):
        raise RuntimeError('Set BASE_URL to the official custom domain before disabling the Render subdomain')
    if render_host and allow_render:
        hosts.append(render_host)
    if production and not hosts:
        raise RuntimeError("Set BASE_URL or RENDER_EXTERNAL_HOSTNAME for production host validation")
    # Check after request identity is initialized so rejected hosts still get
    # safe response headers. Never trust caller-supplied forwarded host headers.
    app.config["V7_TRUSTED_HOSTS"] = hosts if production else []
    origins = {f"{base.scheme}://{base.netloc}"} if base.scheme in {"http", "https"} and base.netloc else set()
    if render_host and allow_render:
        origins.add("https://" + render_host)

    @app.before_request
    def boundaries():
        # Reject the provider hostname before routing or processing any payload.
        # Forwarded Host headers cannot restore access to the disabled address.
        if (production and render_host and not allow_render
                and request.host.partition(':')[0].lower().rstrip('.') == render_host.lower().rstrip('.')):
            abort(404)
        trusted = app.config["V7_TRUSTED_HOSTS"]
        if trusted:
            get_host(request.environ, trusted_hosts=trusted)
        if request.method not in {"POST", "PUT", "PATCH", "DELETE"}:
            return
        management = request.path.startswith(("/admin/", "/auth/", "/files/", "/analytics/", "/__diag/", "/billing/", "/business-applications/")) or request.path in {"/mode", "/oauth/authorize"}
        if not management or request.path == "/billing/stripe/webhook":
            return
        if request.headers.get("Sec-Fetch-Site") == "cross-site":
            abort(403, description="cross_origin_write")
        origin = request.headers.get("Origin")
        allowed = origins if production else {request.host_url.rstrip("/")}
        if origin is not None and origin not in allowed:
            abort(403, description="cross_origin_write")


def install_request_id(app):
    @app.before_request
    def request_id():
        g.request_started = time.monotonic()
        g.request_id = secrets.token_hex(12)
        g.csp_nonce = secrets.token_urlsafe(24)

    @app.after_request
    def protect_response(response):
        response.headers["X-Request-ID"] = g.get("request_id", "-")
        response.headers["X-Content-Type-Options"] = "nosniff"
        if response.status_code == 429:
            response.headers.setdefault("Retry-After", "60")
        analytics_enabled = (response.status_code == 200 and response.mimetype == "text/html"
                             and bool(measurement_id_for_request()))
        analytics_script = " https://www.googletagmanager.com" if analytics_enabled else ""
        analytics_connections = (
            " https://www.googletagmanager.com https://www.google-analytics.com"
            " https://region1.google-analytics.com"
        ) if analytics_enabled else ""
        voice = request.path in {"/console/", "/console/home", "/console/home/", "/console/home.html"}
        if voice and os.getenv("V7_VOICE_KEYS_JSON"):
            analytics_connections += " wss://voice-js.roaming.twilio.com https://eventgw.twilio.com https://eventgw.us1.twilio.com"
            analytics_connections += "; media-src 'self' blob: https://sdk.twilio.com"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self' 'nonce-" + g.csp_nonce + "'" + analytics_script + "; "
            "style-src 'self' 'unsafe-inline'; img-src 'self' https: data:; "
            "connect-src 'self'" + analytics_connections + "; object-src 'none'; base-uri 'self'; form-action 'self'"
        )
        render_host = os.getenv("RENDER_EXTERNAL_HOSTNAME", "").strip().lower().rstrip(".")
        is_render_host = bool(
            render_host and request.host.partition(":")[0].lower().rstrip(".") == render_host
        )
        if (is_render_host
                or request.path.startswith(NON_INDEXABLE_PREFIXES)
                or (request.path == "/privacy" and "tenant" in request.args)):
            response.headers["X-Robots-Tag"] = "noindex, nofollow"
        private = request.path.startswith((
            "/admin", "/auth", "/billing", "/files", "/analytics", "/__diag", "/console",
            "/mcp", "/oauth", "/api/v1", "/mode", "/version", "/export_catalog_csv",
            "/catalog_webhook", "/channels/", "/whatsapp/", "/business-applications",
            "/chat_api", "/chat/",
        ))
        if private or request.path == "/chat_ui":
            response.headers["Cache-Control"] = "no-store"
            response.headers["Referrer-Policy"] = "no-referrer"
        if private:
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Content-Security-Policy"] += "; frame-ancestors 'none'"
        elif request.path == "/chat_ui":
            origins = g.get("chat_origins", [])
            response.headers["Content-Security-Policy"] += "; frame-ancestors 'self' " + " ".join(origins)
        elif response.mimetype == "text/html":
            response.headers["Content-Security-Policy"] += "; frame-ancestors 'self'"
        if g.get("console_immutable_asset") and response.status_code in {200, 304}:
            response.headers["Cache-Control"] = "private, max-age=31536000, immutable"
        session_cookie_name = app.config.get("SESSION_COOKIE_NAME", "session")
        has_session_write = session.modified or ("Set-Cookie" in response.headers)
        has_session_cookie = session_cookie_name in request.cookies
        if (_is_stateless_public_get()
                and not has_session_write
                and not has_session_cookie):
            # Templates may read session.get('_csrf', '') for anonymous visitors;
            # with no incoming session cookie and no write, the response does not vary by Cookie.
            session.accessed = False
        if (request.path.startswith("/static/")
                and response.status_code in {200, 304}
                and not has_session_write):
            if request.args.get("v") or request.path.endswith((".woff2", ".woff")):
                response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
            else:
                response.headers["Cache-Control"] = "public, max-age=86400, stale-while-revalidate=604800"
        if (request.path in PUBLIC_DISCOVERY_CACHE_PATHS
                and response.status_code == 200
                and not private
                and not is_render_host
                and not has_session_write
                and (request.path == "/.well-known/security.txt" or "X-Robots-Tag" not in response.headers)):
            response.headers.setdefault("Cache-Control", "public, max-age=3600, stale-while-revalidate=86400")
        if (response.status_code == 200
                and response.mimetype == "text/html"
                and not private
                and request.path != "/chat_ui"
                and "X-Robots-Tag" not in response.headers):
            response.headers.setdefault("Content-Signal", CONTENT_SIGNAL_VALUE)
            if not any("/llms.txt" in item for item in response.headers.getlist("Link")):
                response.headers.add("Link", LLMS_LINK_HEADER)
            if not has_session_write and not has_session_cookie:
                response.headers.setdefault("Cache-Control", "public, max-age=300, stale-while-revalidate=3600")
            elif has_session_write:
                response.headers.setdefault("Cache-Control", "private, no-store")
        if app.config["SESSION_COOKIE_SECURE"]:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response


def install_request_validation(app):
    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate_json_key")
            result[key] = value
        return result

    def finite_number(value):
        number = float(value)
        if not math.isfinite(number):
            raise ValueError("nonfinite_number")
        return number

    def reject_constant(_value):
        raise ValueError("nonfinite_number")

    @app.before_request
    def validate_request():
        if request.path.startswith('/channels/'):
            request.max_content_length = 65536
        if any(len(request.args.getlist(key)) > 1 for key in request.args):
            abort(400, description="duplicate_query_parameter")
        if request.path.startswith("/api/v1/"):
            request.max_content_length = 65536
        if not request.is_json or request.path.startswith("/whatsapp/") or request.path == "/mcp":
            return
        try:
            value = json.loads(request.get_data(), object_pairs_hook=unique_object,
                               parse_constant=reject_constant, parse_float=finite_number)
        except (ValueError, RecursionError):
            abort(400, description="invalid_json")
        pending = [(value, 0)]
        while pending:
            item, depth = pending.pop()
            if depth > 32:
                abort(400, description="json_too_deep")
            if isinstance(item, dict):
                pending.extend((child, depth + 1) for child in item.values())
            elif isinstance(item, list):
                pending.extend((child, depth + 1) for child in item)


def install_rate_limit(app, settings):
    buckets = {}
    lock = Lock()

    @app.before_request
    def limit():
        # Do not trust caller-supplied forwarded IP headers.
        ip = request.remote_addr or "unknown"
        login = request.method == "POST" and request.path in {"/auth/login", "/admin/login", "/auth/mfa/confirm", "/auth/register", "/auth/register/confirm", "/auth/password/reset", "/auth/password/reset/confirm", "/auth/password/change", "/auth/account/email", "/auth/account/email/confirm"}
        if login:
            from service.session_store import allow_login
            if not allow_login(ip):
                abort(429)
        general_rate = max(1, settings.RATE_LIMIT_PER_MIN)
        general_capacity = general_rate + max(0, settings.RATE_LIMIT_BURST)
        limits = [((ip, "request"), general_rate, general_capacity)]
        if request.path == "/chat/updates" or (request.method == "GET" and request.path.startswith("/admin/api/takeover")):
            # Open chats check for new messages every few seconds. Their own bucket
            # keeps that from using up the allowance for sending messages.
            limits = [((ip, "live_updates"), 150, 200)]
        key, rate, capacity = (ip, "login"), 5, 5
        if not login and request.path in {"/chat_api", "/chat/actions", "/chat/booking", "/chat/transcribe", "/chat/navigation-click"}:
            key, rate, capacity = (ip, "public_chat"), 30, 40
        elif request.path.startswith("/admin/api/takeover") or request.path == "/chat/updates":
            # Staff answering several customers write more often than settings change.
            key, rate, capacity = (ip, "takeover"), 40, 60
            if request.method == "GET" or request.path == "/chat/updates":
                key = None
        elif not login and request.path.startswith(("/analytics", "/admin/api/")) and request.method == "GET":
            key, rate, capacity = (ip, "analytics"), 30, 40
        elif not login and request.method in {"POST", "PUT", "PATCH", "DELETE"} and request.path.startswith(("/admin", "/files", "/business-applications", "/billing/ai-budget")):
            key, rate, capacity = (ip, "management_write"), 20, 25
        else:
            key = (ip, "login") if login else None
        if key is not None:
            limits.append((key, rate, capacity))
        now = time.monotonic()
        with lock:
            if len(buckets) > 10000:
                for stale in [k for k, (_, timestamp) in buckets.items() if now - timestamp > 600]:
                    buckets.pop(stale, None)
                if any(key not in buckets for key, _, _ in limits) and len(buckets) > 10000:
                    abort(429)
            available = []
            for key, rate, capacity in limits:
                tokens, previous = buckets.get(key, (capacity, now))
                tokens = min(capacity, tokens + (now - previous) * rate / 60)
                if tokens < 1:
                    buckets[key] = (tokens, now)
                    app.logger.warning("SECURITY rate_limited scope=%s", key[1])
                    abort(429)
                available.append((key, tokens))
            for key, tokens in available:
                buckets[key] = (tokens - 1, now)


def install_csrf(app, settings):
    @app.before_request
    def csrf():
        if request.path in {'/channels/email/webhook', '/channels/phone/incoming', '/channels/phone/turn',
                            '/channels/phone/poll', '/channels/phone/handover', '/channels/phone/status'}:
            return  # Each exact provider endpoint verifies its own signature.
        if request.method == 'POST' and request.path.startswith('/sync/hooks/'):
            return  # Verified with the data source's own signing secret.
        # Webhooks and chat have separate authentication.
        if request.path in {"/chat_api", "/chat/actions", "/chat/transcribe", "/chat/navigation-click", "/chat/performance", "/chat/updates", "/whatsapp/webhook", "/whatsapp/status", "/catalog_webhook", "/billing/stripe/webhook", "/mcp", "/oauth/token"} or request.blueprint in {'vertex_api', 'meta_social'}:
            return
        if _is_stateless_public_get():
            return
        if "_csrf" not in session:
            session["_csrf"] = secrets.token_urlsafe(32)
        if request.method in {"GET", "HEAD", "OPTIONS"}:
            return
        data = request.get_json(silent=True) if request.is_json else None
        supplied = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token")
        if not supplied and isinstance(data, dict):
            supplied = data.get("csrf_token")
        if not isinstance(supplied, str) or not hmac.compare_digest(supplied.encode(), session["_csrf"].encode()):
            abort(403, description="csrf_failed")


def install_timing_metrics(app, container):
    @app.before_request
    def start_timer():
        g.started = g.get('request_started', time.monotonic())

    @app.after_request
    def elapsed(response):
        if hasattr(g, "started"):
            response.headers["Server-Timing"] = f'app;dur={(time.monotonic() - g.started) * 1000:.1f}'
        return response

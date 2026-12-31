"""Flask application factory: settings, middleware, blueprints, error handlers and security headers."""
from __future__ import annotations

import mimetypes
import os
from datetime import timedelta
from pathlib import Path
from typing import Any, Dict, Optional

from flask import Flask, jsonify, redirect, render_template, request, session
from markupsafe import escape
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

from app.config import Settings, load_settings
from app.logging_setup import configure_logging
from app.json_provider import StrictJSONProvider
from app.container import Container
from app.public_analytics import measurement_id_for_request
from app.public_widget import widget_tenant_for_request
from app import middleware

from service.analytics_db import init_db as init_analytics_db
from service.public_agentic import (
    get_comparison_pages,
    public_canonical_redirect_paths,
    v7_build_page_graph,
)


REPO_ROOT = Path(__file__).resolve().parents[1]
DASHBOARD_DIR = REPO_ROOT / "dashboard"
TEMPLATES_DIR = DASHBOARD_DIR / "templates"
STATIC_DIR = DASHBOARD_DIR / "static"

mimetypes.add_type("font/woff2", ".woff2")


# ---------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------
def _wants_json_response() -> bool:
    p = (request.path or "").lower()

    if p.startswith((
        "/admin/api",
        "/business-applications",
        "/api/v1",
        "/mcp",
        "/oauth",
        "/analytics",
        "/chat_api",
        "/chat/actions",
        "/chat/booking",
        "/chat/transcribe",
        "/chat/navigation-click",
        "/chat_ui",
        "/webchat",
        "/whatsapp",
        "/__diag",
        "/files",
        "/health",
        "/healthz",
        "/catalog",
        "/auth",
        "/mode",
        "/version",
    )):
        return True

    accept = (request.headers.get("Accept") or "").lower()
    xrw = (request.headers.get("X-Requested-With") or "").lower()
    return ("application/json" in accept) or (xrw == "xmlhttprequest")


# ---------------------------------------------------------------------
# Blueprint registration (MATCHES YOUR TREE)
# ---------------------------------------------------------------------
def _register_blueprints(app: Flask) -> None:
    """
    IMPORTANT:
    routes/ is TOP-LEVEL in this repo (NOT app/routes).
    All imports must reflect that.
    """
    from routes.health_routes import bp as health_bp
    from routes.webchat_routes import bp as webchat_bp
    from routes.whatsapp_routes import bp as whatsapp_bp
    from routes.analytics_routes import bp as analytics_bp
    from routes.admin_routes import bp as admin_bp
    from routes.files_routes import bp as files_bp
    from routes.auth_routes import bp as auth_bp
    from routes.oidc_routes import bp as oidc_bp
    from routes.diag_routes import bp as diag_bp
    from routes.catalog_routes import bp as catalog_bp
    from routes.conversion_routes import bp as conversion_bp
    from routes.mode_routes import bp as mode_bp
    from routes.owner_console_routes import bp as owner_console_bp
    from routes.privacy_routes import bp as privacy_bp
    from routes.public_seo_routes import bp as public_seo_bp

    app.register_blueprint(health_bp)
    app.register_blueprint(webchat_bp)
    from routes.meta_social_routes import bp as meta_social_bp
    app.register_blueprint(meta_social_bp)
    app.register_blueprint(whatsapp_bp)
    from routes.business_channel_routes import bp as business_channels_bp
    app.register_blueprint(business_channels_bp)
    from routes.campaign_routes import bp as campaigns_bp
    app.register_blueprint(campaigns_bp)
    app.register_blueprint(analytics_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(files_bp)
    app.register_blueprint(auth_bp)
    from routes.business_application_routes import bp as business_applications_bp
    app.register_blueprint(business_applications_bp)
    from routes.business_application_routes import application_error
    from service.business_applications import ApplicationError
    app.register_error_handler(ApplicationError, application_error)
    app.register_blueprint(oidc_bp)
    app.register_blueprint(diag_bp)
    app.register_blueprint(catalog_bp)
    app.register_blueprint(conversion_bp)
    app.register_blueprint(mode_bp)
    app.register_blueprint(owner_console_bp)
    app.register_blueprint(privacy_bp)
    app.register_blueprint(public_seo_bp)
    from routes.billing_routes import bp as billing_bp
    app.register_blueprint(billing_bp)
    from routes.usage_billing_routes import bp as usage_billing_bp
    app.register_blueprint(usage_billing_bp)
    from routes.ai_budget_routes import bp as ai_budget_bp
    app.register_blueprint(ai_budget_bp)

    from routes.admin_api_routes import bp as admin_api_bp
    app.register_blueprint(admin_api_bp)
    from routes.model_settings_routes import bp as model_settings_bp
    app.register_blueprint(model_settings_bp)
    from routes.mcp_routes import bp as mcp_bp
    from routes.mcp_oauth_routes import bp as mcp_oauth_bp
    from routes.vertex_api_routes import bp as vertex_api_bp
    app.register_blueprint(mcp_bp)
    app.register_blueprint(mcp_oauth_bp)
    app.register_blueprint(vertex_api_bp)
    from routes.data_sync_routes import bp as data_sync_bp
    app.register_blueprint(data_sync_bp)


# ---------------------------------------------------------------------
# Error handlers
# ---------------------------------------------------------------------
def _install_error_handlers(app: Flask) -> None:
    @app.errorhandler(HTTPException)
    def handle_http(err: HTTPException):
        # Only expose known, safe login reasons. Other internal descriptions
        # must not appear in API errors or operational logs.
        login_messages = {
            "mfa_setup_required": "Your password was accepted. Complete authenticator setup and verification in the console before signing in.",
            "csrf_failed": "Your sign-in page expired or its cookie was blocked. Reload the page, allow cookies for this site, and try again.",
        }
        reason = err.description if request.path in {"/auth/login", "/admin/login"} and err.code == 403 and err.description in login_messages else None
        app.logger.warning("HTTP %s %s %s reason=%s", err.code, request.method, request.path, reason or "request_rejected")

        if _wants_json_response():
            key = (err.name or "error").lower().replace(" ", "_")
            if reason:
                return jsonify({"error": reason, "message": login_messages[reason], "status": err.code}), err.code
            return jsonify({"error": key, "status": err.code}), err.code

        if reason:
            return (f"<h1>Sign-in required</h1><p>{escape(login_messages[reason])}</p>"
                    '<a href="/console/">Open console sign-in</a>', err.code)
        if err.code == 404 and (TEMPLATES_DIR / "404.html").is_file():
            resp = app.make_response(render_template(
                "404.html",
                site_origin=app.container.settings.BASE_URL.rstrip("/"),  # type: ignore[attr-defined]
            ))
            resp.headers["X-Robots-Tag"] = "noindex, nofollow"
            return resp, 404
        return (
            f"<h1>{err.code} {escape(err.name)}</h1>"
            f"<p>{escape(err.description)}</p>",
            err.code,
        )

    @app.errorhandler(Exception)
    def handle_exception(err: Exception):
        app.logger.exception("UNHANDLED_EXCEPTION %s %s", request.method, request.path)

        if _wants_json_response():
            return jsonify({"error": "server_error"}), 500

        return (
            "<h1>500 Server Error</h1>"
            "<p>Check server logs.</p>",
            500,
        )


# ---------------------------------------------------------------------
# App factory
# ---------------------------------------------------------------------
def create_app(config_override: Optional[Dict[str, Any]] = None) -> Flask:
    storage_backend = os.getenv("V7_STORAGE_BACKEND", "sqlite").strip().lower()
    if storage_backend not in {"sqlite", "postgres"}:
        raise RuntimeError("Unsupported V7_STORAGE_BACKEND value")
    settings: Settings = load_settings(config_override)
    if storage_backend == "postgres":
        from service.storage_readiness import validate_postgres_storage
        validate_postgres_storage(settings.BUSINESS_KEY)
    configure_logging(settings)
    import logging
    from service.schema_readiness import log_boot_status
    log_boot_status(logging.getLogger('v7.schema'))

    # Analytics is used for leads, usage and sales. Do not serve writes when
    # its database failed to initialize.
    init_analytics_db()

    app = Flask(
        __name__,
        template_folder=str(TEMPLATES_DIR),
        static_folder=str(STATIC_DIR),
        static_url_path="/static",
    )
    app.json = StrictJSONProvider(app)

    app.logger.info(
        "Flask paths repo_root=%s templates=%s static=%s",
        REPO_ROOT,
        TEMPLATES_DIR,
        STATIC_DIR,
    )

    app.config["SECRET_KEY"] = settings.SECRET_KEY
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    # Render terminates HTTPS before proxying to Gunicorn. Its public service
    # still needs Secure cookies even when no explicit BASE_URL is configured.
    app.config["SESSION_COOKIE_SECURE"] = settings.BASE_URL.startswith("https://") or os.getenv("RENDER") == "true"
    app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(seconds=max(300, settings.SESSION_MAX_AGE_SECONDS))
    app.config["SESSION_REFRESH_EACH_REQUEST"] = False
    app.config["MAX_CONTENT_LENGTH"] = 1024 * 1024
    app.config["TESTING"] = bool((config_override or {}).get("TESTING", False))

    if settings.TRUST_PROXY_COUNT > 0:
        app.wsgi_app = ProxyFix(  # type: ignore[assignment]
            app.wsgi_app,
            x_for=settings.TRUST_PROXY_COUNT,
            x_proto=settings.TRUST_PROXY_COUNT,
        )

    # Container
    container = Container(settings)
    app.container = container  # type: ignore[attr-defined]

    @app.context_processor
    def _public_analytics_context():
        return {"ga4_measurement_id": measurement_id_for_request()}

    @app.context_processor
    def _public_widget_context():
        return {"public_widget_tenant": widget_tenant_for_request()}

    app.jinja_env.globals["v7_build_page_graph"] = v7_build_page_graph

    @app.context_processor
    def _public_promotion_context():
        if request.endpoint == 'root' or request.blueprint == 'public_seo':
            from service.platform_promotions import public_flags
            return {'setup_offer_enabled': public_flags()['setup_enabled'],
                    'setup_assistance_available': public_flags()['assistance_enabled'],
                    'comparison_pages': get_comparison_pages()}
        return {}

    from service.login_limiter import LoginAttemptLimiter

    app.extensions["auth_login_limiter"] = LoginAttemptLimiter(
        max_attempts=settings.AUTH_LOGIN_MAX_ATTEMPTS,
        window_seconds=settings.AUTH_LOGIN_WINDOW_SECONDS,
    )

    # Middleware
    middleware.install_request_id(app)
    middleware.install_request_boundaries(app, settings)
    middleware.install_request_validation(app)
    middleware.install_rate_limit(app, settings)
    middleware.install_csrf(app, settings)
    middleware.install_timing_metrics(app, container)

    @app.before_request
    def _canonical_public_trailing_slash():
        if request.method not in {"GET", "HEAD"}:
            return None
        path = request.path
        if path == "/" or not path.endswith("/"):
            return None
        stripped = path.rstrip("/")
        if stripped not in public_canonical_redirect_paths():
            return None
        query = request.query_string.decode("utf-8", errors="ignore")
        target = f"{stripped}?{query}" if query else stripped
        return redirect(target, code=301)

    # Routes + errors
    _register_blueprints(app)
    _install_error_handlers(app)

    @app.after_request
    def _security_headers(response):
        # middleware.protect_response owns nosniff, CSP, HSTS and caching; this
        # hook only adds the two policies that depend on the page being served.
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        voice_home = bool(os.getenv("V7_VOICE_KEYS_JSON")) and request.path in {
            "/console/", "/console/home", "/console/home/", "/console/home.html"}
        speech_page = voice_home or (request.path.rstrip('/').removesuffix('.html') == '/console/channels' and request.args.get('view', 'overview') in {'overview', 'website', 'phone'}) or request.path in {
            "/chat_ui", "/console/test", "/console/test/", "/console/test.html",
            "/console/website", "/console/website/", "/console/website.html",
        }
        response.headers.setdefault("Permissions-Policy", "camera=(), geolocation=(), microphone=(self)" if speech_page else "camera=(), geolocation=(), microphone=()")
        return response

    # Root
    @app.get("/")
    def root():
        site_origin = settings.BASE_URL.rstrip("/")
        from service.plan_catalog import public_ai_credit_prices, vat_percent, public_plans
        from service import referrals
        return render_template("home.html", site_origin=site_origin,
                               canonical_url=site_origin + "/", subscription_plans=public_plans(),
                               bing_site_verification=os.getenv("BING_SITE_VERIFICATION", "").strip(),
                               yandex_verification=os.getenv("YANDEX_VERIFICATION", "").strip(),
                               ai_credit_prices=public_ai_credit_prices(),
                               subscription_vat_percent=vat_percent(),
                               referral_offer=referrals.program(settings.BUSINESS_KEY))

    # Health (Render)
    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    from service.application_notifications import start as start_application_notifications
    from service.channel_worker import start as start_business_channels
    from service.ai_budget_worker import start as start_ai_budget
    from service.sync_worker import start as start_business_sync
    # Start after Gunicorn forks, including deployments using --preload. Health
    # checks also start the workers; no customer request needs to arrive first.
    # Threads started in the preload master do not survive fork.
    @app.before_request
    def _start_business_channels():
        start_application_notifications(app)
        start_business_channels(app)
        start_ai_budget(app)
        start_business_sync(app)
    return app

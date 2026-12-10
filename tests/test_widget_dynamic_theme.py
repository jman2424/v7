"""Dynamic dark/light widget appearance toggle: owner-controlled, validated, and tenant-scoped."""
from __future__ import annotations

import json
import re

import pytest
from werkzeug.exceptions import BadRequest

from service.business_validation import validate_settings
from tests.conftest import set_test_identity


def _operator(client):
    with client.session_transaction() as state:
        set_test_identity(client, state, {"id": "theme-operator", "roles": ["platform_admin"], "tenant": "EXAMPLE"})


def test_dynamic_theme_defaults_off_and_toggles_cleanly_in_api_embed_and_chat_ui(client, app):
    _operator(client)
    initial = client.get("/admin/api/widget?tenant=EXAMPLE")
    assert initial.status_code == 200
    assert initial.json["widget"]["dynamic_theme"] is False

    base_payload = {
        "chat_title": "Adaptive assistant",
        "assistant_name": "Adaptive assistant",
        "greeting": "Hello!",
        "style": "studio",
        "accent_color": "#176446",
        "background_color": "#FFFFFF",
        "surface_color": "#F5F7F2",
        "text_color": "#14261D",
        "bubble_color": "#E4EFE6",
        "allowed_origins": ["https://shop.example.test"],
    }

    # Enable dynamic dark/light mode.
    enabled = client.put("/admin/api/widget?tenant=EXAMPLE", json={**base_payload, "dynamic_theme": True})
    assert enabled.status_code == 200
    assert enabled.json["widget"]["dynamic_theme"] is True

    read_on = client.get("/admin/api/widget?tenant=EXAMPLE")
    assert read_on.json["widget"]["dynamic_theme"] is True

    script_on = client.get("/widget.js?tenant=EXAMPLE")
    assert script_on.status_code == 200
    match = re.search(r"var config = (.*);", script_on.text)
    assert match
    config_on = json.loads(match.group(1))
    assert config_on["dynamicTheme"] is True
    assert "V7_HOST_THEME" in script_on.text
    assert "detectHostTheme" in script_on.text

    ui_on = client.get("/chat_ui?tenant=EXAMPLE")
    assert ui_on.status_code == 200
    assert '<meta name="color-scheme" content="light dark" />' in ui_on.text
    assert "dynamicTheme: true" in ui_on.text

    # Turn dynamic dark/light mode back off -> fixed light preset colour-scheme.
    disabled = client.put("/admin/api/widget?tenant=EXAMPLE", json={**base_payload, "dynamic_theme": False})
    assert disabled.status_code == 200
    assert disabled.json["widget"]["dynamic_theme"] is False

    script_off = client.get("/widget.js?tenant=EXAMPLE")
    config_off = json.loads(re.search(r"var config = (.*);", script_off.text).group(1))
    assert config_off["dynamicTheme"] is False

    ui_off = client.get("/chat_ui?tenant=EXAMPLE")
    assert '<meta name="color-scheme" content="light" />' in ui_off.text
    assert "dynamicTheme: false" in ui_off.text


@pytest.mark.parametrize("bad_value", ["true", "yes", 1, [], {}])
def test_dynamic_theme_rejects_non_boolean_values(client, bad_value):
    _operator(client)
    res = client.put("/admin/api/widget?tenant=EXAMPLE", json={
        "chat_title": "Assistant",
        "style": "studio",
        "accent_color": "#176446",
        "dynamic_theme": bad_value,
        "allowed_origins": [],
    })
    assert res.status_code == 400


def test_branding_schema_validates_dynamic_theme():
    validate_settings("branding.json", {"widget": {"style": "studio", "dynamic_theme": True}})
    validate_settings("branding.json", {"widget": {"style": "midnight", "dynamic_theme": False}})
    with pytest.raises(BadRequest):
        validate_settings("branding.json", {"widget": {"style": "studio", "dynamic_theme": "dark"}})


def test_internal_platform_widget_defaults_dynamic_on_and_deduplicates_v7_logo(client, app, monkeypatch):
    from dataclasses import replace
    from service import subscriptions
    monkeypatch.setattr(subscriptions, "internal_business", lambda tenant: tenant == "VERTEX")
    app.container.settings = replace(app.container.settings, PLATFORM_MARKETING_TENANT="VERTEX")
    from service.tenant_service import TenantService
    TenantService(app.container.storage).create_tenant("VERTEX", "Vertex Seven")
    app.container.storage.write_json("VERTEX", "branding.json", {
        "widget": {
            "style": "studio",
            "assistant_name": "Vertex Seven assistant",
            "chat_title": "Ask about V7 Agents",
            "avatar": "/static/img/logo.svg",
            "company_logo_url": "https://vertex-seven.com/static/img/v7-logo.svg",
            "allowed_origins": ["https://vertex-seven.com"],
        }
    }, snapshot=False)
    app.container.invalidate_tenant("VERTEX")

    script = client.get("/widget.js?tenant=VERTEX")
    assert script.status_code == 200
    match = re.search(r"var config = (.*);", script.text)
    assert match, script.text
    config = json.loads(match.group(1))
    assert config["dynamicTheme"] is True

    ui = client.get("/chat_ui?tenant=VERTEX")
    assert ui.status_code == 200
    assert '<meta name="color-scheme" content="light dark" />' in ui.text
    assert "dynamicTheme: true" in ui.text
    assert 'class="widget__brand-logo"' not in ui.text

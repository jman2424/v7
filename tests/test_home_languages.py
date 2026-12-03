"""The public site stays English-only without requesting translation assets."""

import pytest


@pytest.mark.parametrize("path", ["/", "/pricing", "/solutions/website-chatbot", "/cookies", "/privacy"])
def test_public_pages_stay_english_and_use_no_translation_assets(client, path):
    client.set_cookie("v7_preferences", "all")
    client.set_cookie("v7_language", "fr")
    response = client.get(path, headers={"Accept-Language": "fr-FR,ar;q=0.9"})
    assert response.status_code == 200
    assert '<html lang="en"' in response.text
    for marker in ("home-i18n.js", "ui-i18n.js", "data-language-picker", "data-consent-language", "data-i18n"):
        assert marker not in response.text


@pytest.mark.parametrize("name", ["js/home-i18n.js", "js/ui-i18n.js", "i18n/home.json"])
def test_retired_public_translation_assets_are_not_served(client, name):
    assert client.get(f"/static/{name}").status_code == 404

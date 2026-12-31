"""TARGET-calendar freshness for the ECB USD/GBP reference, with frozen clocks."""
from datetime import date, datetime
from zoneinfo import ZoneInfo
import io
import json
import secrets

import pytest

from service import analytics_db, plan_usage, subscriptions, usage_currency, usage_wallet
from service.ai_budget_rates import public_rates
from tests.conftest import set_test_identity

UK = ZoneInfo("Europe/London")


def uk(year, month, day, hour=0, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=UK)


def reference(rate_date, rate=0.75, stale=False):
    return {"rate": rate, "date": rate_date, "source": "synthetic", "stale": stale}


def freeze(monkeypatch, when):
    monkeypatch.setattr(usage_currency, "_now", lambda: when)


@pytest.fixture
def no_network(monkeypatch):
    monkeypatch.setattr(usage_currency, "urlopen",
                        lambda *args, **kwargs: pytest.fail("Freshness tests must not fetch a live rate"))


def test_easter_sunday_matches_known_western_dates():
    assert usage_currency._easter_sunday(2024) == date(2024, 3, 31)
    assert usage_currency._easter_sunday(2026) == date(2026, 4, 5)
    assert usage_currency._easter_sunday(2027) == date(2027, 3, 28)


@pytest.mark.parametrize("day,closed", [
    (date(2027, 1, 1), True),
    (date(2027, 1, 2), True),
    (date(2027, 3, 26), True),
    (date(2027, 3, 29), True),
    (date(2026, 5, 1), True),
    (date(2026, 12, 25), True),
    (date(2026, 12, 26), True),
    (date(2026, 12, 31), False),
    (date(2027, 1, 4), False),
    (date(2027, 3, 25), False),
    (date(2027, 3, 30), False),
])
def test_target_closing_days(day, closed):
    assert usage_currency.target_closed(day) is closed


@pytest.mark.parametrize("when", [
    uk(2027, 1, 4, 0, 0),
    uk(2027, 1, 4, 9, 0),
    uk(2027, 1, 4, 14, 59),
])
def test_new_year_gap_keeps_31_december_rate_current_until_monday_publication(when):
    assert usage_currency.expected_latest_publication_date(when) == date(2026, 12, 31)
    assert usage_currency.rate_is_current(reference("2026-12-31"), now=when) is True


def test_monday_after_publication_accepts_a_fresh_4_january_rate():
    when = uk(2027, 1, 4, 15, 0)
    assert usage_currency.expected_latest_publication_date(when) == date(2027, 1, 4)
    assert usage_currency.rate_is_current(reference("2027-01-04"), now=when) is True
    assert usage_currency.rate_is_current(reference("2026-12-31"), now=when) is True


@pytest.mark.parametrize("when,rate_date", [
    (uk(2026, 12, 27, 12, 0), "2026-12-24"),
    (uk(2026, 12, 28, 9, 0), "2026-12-24"),
    (uk(2026, 12, 28, 16, 0), "2026-12-24"),
    (uk(2026, 12, 29, 9, 0), "2026-12-24"),
    (uk(2026, 12, 29, 9, 0), "2026-12-28"),
])
def test_christmas_gap_keeps_the_latest_published_rate_current(when, rate_date):
    assert usage_currency.rate_is_current(reference(rate_date), now=when) is True


@pytest.mark.parametrize("when", [
    uk(2027, 3, 26, 9, 0),
    uk(2027, 3, 27, 12, 0),
    uk(2027, 3, 28, 12, 0),
    uk(2027, 3, 29, 9, 0),
    uk(2027, 3, 30, 9, 0),
])
def test_easter_2027_gap_keeps_25_march_rate_current(when):
    assert usage_currency.rate_is_current(reference("2027-03-25"), now=when) is True


def test_may_day_gap_keeps_the_previous_target_rate_current():
    when = uk(2026, 5, 4, 9, 0)
    assert usage_currency.expected_latest_publication_date(when) == date(2026, 4, 30)
    assert usage_currency.rate_is_current(reference("2026-04-30"), now=when) is True


def test_rate_several_target_business_days_behind_is_stale():
    when = uk(2027, 1, 6, 16, 0)
    assert usage_currency.rate_is_current(reference("2026-12-31"), now=when) is False
    assert usage_currency.rate_is_current(reference("2026-12-24"), now=uk(2027, 1, 4, 9, 0)) is False


@pytest.mark.parametrize("payload", [
    None,
    {},
    reference("2027-01-05"),
    reference("2026-12-31", rate=float("nan")),
    reference("2026-12-31", rate=0),
    reference("2026-12-31", rate=-0.75),
    reference("2026-12-31", rate=10),
    reference("2026-12-31", rate=11),
    {"rate": 0.75, "stale": False},
    {"rate": 0.75, "date": "not-a-date", "stale": False},
    reference("2026-12-31", stale=True),
])
def test_missing_invalid_future_and_flagged_rates_fail_closed(payload):
    assert usage_currency.rate_is_current(payload, now=uk(2027, 1, 4, 9, 0)) is False


def test_cached_and_configured_rates_use_the_shared_freshness_rule(tmp_path, monkeypatch, no_network):
    monkeypatch.setattr(analytics_db, "DB_PATH", str(tmp_path / "rates.db"))
    freeze(monkeypatch, uk(2027, 1, 4, 9, 0))
    with analytics_db._conn() as con:
        con.execute("""CREATE TABLE IF NOT EXISTS usage_exchange_rate (
            pair TEXT PRIMARY KEY, rate REAL NOT NULL, rate_date TEXT NOT NULL)""")
        con.execute("INSERT OR REPLACE INTO usage_exchange_rate VALUES ('USD/GBP', 0.75, '2026-12-31')")
    saved = usage_currency.cached_gbp_rate()
    assert saved["stale"] is False
    assert usage_currency.rate_is_current(saved) is True

    monkeypatch.setenv("V7_USAGE_USD_GBP_RATE", "0.81")
    monkeypatch.setenv("V7_USAGE_RATE_DATE", "2026-12-31")
    configured = usage_currency.cached_gbp_rate()
    assert configured["source"] == "Configured operator rate"
    assert configured["stale"] is False

    monkeypatch.setenv("V7_USAGE_RATE_DATE", "2026-12-20")
    assert usage_currency.cached_gbp_rate()["stale"] is True
    monkeypatch.setenv("V7_USAGE_RATE_DATE", "2027-01-05")
    assert usage_currency.cached_gbp_rate() is None
    monkeypatch.setenv("V7_USAGE_USD_GBP_RATE", "NaN")
    monkeypatch.setenv("V7_USAGE_RATE_DATE", "2026-12-31")
    assert usage_currency.cached_gbp_rate() is None


def test_refresh_uses_target_today_and_keeps_the_saved_holiday_rate(tmp_path, monkeypatch):
    monkeypatch.setattr(analytics_db, "DB_PATH", str(tmp_path / "rates.db"))
    freeze(monkeypatch, uk(2027, 1, 4, 9, 0))
    monkeypatch.setattr(usage_currency, "_next_refresh", 0)
    payload = {"base": "USD", "quote": "GBP", "rate": 0.75, "date": "2026-12-31"}
    monkeypatch.setattr(usage_currency, "urlopen",
                        lambda *args, **kwargs: io.BytesIO(json.dumps(payload).encode()))
    result = usage_currency.gbp_rate()
    assert result["date"] == "2026-12-31"
    assert result["stale"] is False


@pytest.fixture
def funded_wallet(tmp_path, monkeypatch):
    monkeypatch.setenv("SECURITY_DB_PATH", str(tmp_path / "security.db"))
    monkeypatch.setattr(analytics_db, "DB_PATH", str(tmp_path / "analytics.db"))
    monkeypatch.setenv("V7_USAGE_MARKUP_PERCENT", "0")
    usage_wallet.adjust("ALPHA", 500, "Test prepaid funding", "test-admin", secrets.token_hex(16))
    return tmp_path


def test_wallet_plan_usage_and_public_prices_accept_the_new_year_gap_rate(funded_wallet, monkeypatch):
    freeze(monkeypatch, uk(2027, 1, 4, 9, 0))
    rate = reference("2026-12-31")
    monkeypatch.setattr(usage_currency, "gbp_rate", lambda: dict(rate))
    monkeypatch.setattr(usage_currency, "cached_gbp_rate", lambda: dict(rate))
    held = usage_wallet.reserve_usage("ALPHA", 100)
    assert held
    usage_wallet.settle_usage(held, 0)
    report = usage_wallet.report("ALPHA")
    assert report["exchange_rate"]["stale"] is False
    assert report["paused"] is False

    monkeypatch.setattr(plan_usage, "_plan", lambda tenant: {
        "website_conversations": 2, "whatsapp_messages": 2, "ai_budget_pence": 100})
    reserved = plan_usage.reserve_ai("ALPHA", 100)
    assert reserved is not None
    plan_usage.settle_ai(reserved, 0)
    prices = public_rates()
    assert prices["available"] is True
    assert prices["rate_date"] == "2026-12-31"


def test_wallet_plan_usage_and_public_prices_fail_closed_on_outage_or_invalid_rate(funded_wallet, monkeypatch):
    freeze(monkeypatch, uk(2027, 1, 6, 16, 0))
    monkeypatch.setattr(plan_usage, "_plan", lambda tenant: {
        "website_conversations": 2, "whatsapp_messages": 2, "ai_budget_pence": 100})
    for payload in (None, reference("2026-12-31"), reference("2027-01-07"),
                    reference("2027-01-06", rate=float("nan")), reference("2027-01-06", rate=-1)):
        monkeypatch.setattr(usage_currency, "gbp_rate", lambda payload=payload: None if payload is None else dict(payload))
        monkeypatch.setattr(usage_currency, "cached_gbp_rate", lambda payload=payload: None if payload is None else dict(payload))
        with pytest.raises(usage_wallet.UsagePaused, match="pricing_unavailable"):
            usage_wallet.reserve_usage("ALPHA", 100)
        with pytest.raises(plan_usage.AllowancePaused):
            plan_usage.reserve_ai("ALPHA", 100)
        assert public_rates()["available"] is False


def test_admin_usage_and_subscription_estimates_use_shared_freshness(client, monkeypatch):
    freeze(monkeypatch, uk(2027, 1, 4, 0, 0))
    rate = reference("2026-12-31")
    monkeypatch.setattr(usage_currency, "gbp_rate", lambda: dict(rate))
    monkeypatch.setattr(usage_currency, "cached_gbp_rate", lambda: dict(rate))
    with client.session_transaction() as state:
        set_test_identity(client, state, {"id": "fx-owner", "role": "business_owner", "tenant": "EXAMPLE"})
    response = client.get("/admin/api/api-usage")
    assert response.status_code == 200
    assert response.json["exchange_rate"]["stale"] is False
    assert response.json["exchange_rate"]["date"] == "2026-12-31"

    from service import api_usage
    with analytics_db._conn() as con:
        api_usage._schema(con)
        con.execute("""INSERT INTO api_usage (ts_utc, tenant, channel, purpose, requested_model, model,
            status, cost_nano_usd, price_version) VALUES ('2027-01-04T00:00:00+00:00', 'EXAMPLE', 'web',
            'reply', 'gpt-4o-mini', 'gpt-4o-mini', 'ok', 1000, 'test')""")
    months, current = subscriptions.usage_months("EXAMPLE")
    assert months[0]["calls"] == 1
    assert current["stale"] is False

    freeze(monkeypatch, uk(2027, 1, 6, 16, 0))
    stale = client.get("/admin/api/api-usage")
    assert stale.json["exchange_rate"]["stale"] is True
    _, outdated = subscriptions.usage_months("EXAMPLE")
    assert outdated["stale"] is True

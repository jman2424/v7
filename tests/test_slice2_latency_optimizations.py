"""Tests for Slice 2 latency optimizations: phone inline wait, widget ETag/cache, and activation memoization."""
from __future__ import annotations

from threading import Thread
import time
from xml.etree import ElementTree as ET

from service import channel_worker, subscriptions, tenant_access
from tests.test_business_channel_providers import configured as _configured, fake_answer, phone

configured = _configured


def test_phone_inline_wait_returns_fast_worker_reply_without_polling_redirect(client, app, configured, monkeypatch):
    """When V7_PHONE_INLINE_WAIT_MS is set and the worker finishes promptly, phone_turn skips <Pause><Redirect>."""
    monkeypatch.setenv("V7_PHONE_INLINE_WAIT_MS", "1500")
    monkeypatch.setattr(subscriptions, "internal_business", lambda tenant: False)
    fake_answer(monkeypatch, configured, verified=True)

    original_wake = channel_worker.wake

    def run_worker_async():
        original_wake()
        Thread(target=lambda: (time.sleep(0.03), channel_worker.process_one(configured, "EXAMPLE")), daemon=True).start()

    monkeypatch.setattr(channel_worker, "wake", run_worker_async)

    opening = ET.fromstring(phone(client, app).data)
    action = opening.find("Gather").get("action")
    started = time.perf_counter()
    resp = phone(client, app, action, SpeechResult="When do you open?", Confidence="0.95")
    elapsed_ms = (time.perf_counter() - started) * 1000

    assert resp.status_code == 200
    xml = ET.fromstring(resp.data)
    # Direct Gather reply — no artificial 1-second Pause/Redirect poll!
    assert xml.find("Redirect") is None
    assert xml.find("Gather") is not None
    assert "starting price" in resp.text
    assert elapsed_ms < 1000


def test_phone_inline_wait_falls_back_cleanly_to_redirect_when_worker_is_slow(client, app, configured, monkeypatch):
    """If the worker exceeds V7_PHONE_INLINE_WAIT_MS, phone_turn falls back seamlessly to <Pause><Redirect>."""
    monkeypatch.setenv("V7_PHONE_INLINE_WAIT_MS", "40")
    monkeypatch.setattr(subscriptions, "internal_business", lambda tenant: False)
    fake_answer(monkeypatch, configured, verified=True)

    opening = ET.fromstring(phone(client, app).data)
    action = opening.find("Gather").get("action")
    resp = phone(client, app, action, SpeechResult="When do you open?", Confidence="0.95")

    assert resp.status_code == 200
    xml = ET.fromstring(resp.data)
    assert xml.find("Redirect") is not None
    assert xml.find("Pause") is not None


def test_widget_embed_returns_etag_304_deduplicates_hourly_writes_and_respects_deactivation(client, app, monkeypatch):
    """Widget bootstrap supports ETag/304, writes channel_activity once per hour, and immediately stops when paused."""
    calls = []
    from service import channel_activity as ca
    real_record = ca.record
    monkeypatch.setattr(ca, "record", lambda *args, **kwargs: (calls.append(args), real_record(*args, **kwargs))[1])

    first = client.get("/widget.js?tenant=EXAMPLE")
    assert first.status_code == 200
    etag = first.headers.get("ETag")
    assert etag and etag.startswith('"')
    assert first.headers["Cache-Control"] == "no-cache, max-age=0"

    # Repeat conditional request returns 304 Not Modified (0 bytes) and skips redundant DB write.
    second = client.get("/widget.js?tenant=EXAMPLE", headers={"If-None-Match": etag})
    assert second.status_code == 304
    assert second.data == b""
    assert len(calls) == 1

    # Cloudflare on-the-fly compression weakens ETag to W/"..."; weak revalidation must also return 304.
    weak = client.get("/widget.js?tenant=EXAMPLE", headers={"If-None-Match": f"W/{etag}"})
    assert weak.status_code == 304
    assert weak.data == b""
    assert len(calls) == 1

    # Immediate deactivation bypasses ETag/cache and never serves the widget.
    monkeypatch.setattr(tenant_access, "activation", lambda tenant: {"active": False, "status": "billing_suspended"})
    paused = client.get("/widget.js?tenant=EXAMPLE", headers={"If-None-Match": etag})
    assert paused.status_code == 200
    assert "chat_ui" not in paused.text


def test_activation_memoizes_within_customer_request_only(app, monkeypatch):
    """Customer-facing paths compute activation once per request; admin/billing paths never cache."""
    count = {"n": 0}

    def fake_compute(tenant):
        count["n"] += 1
        return {"active": True, "status": "active"}

    monkeypatch.setattr(tenant_access, "_compute_activation", fake_compute)

    with app.test_request_context("/chat_api", method="POST"):
        assert tenant_access.activation("EXAMPLE")["active"] is True
        assert tenant_access.activation("EXAMPLE")["active"] is True
        assert tenant_access.activation("EXAMPLE")["active"] is True
    assert count["n"] == 1

    with app.test_request_context("/billing/subscription", method="GET"):
        tenant_access.activation("EXAMPLE")
        tenant_access.activation("EXAMPLE")
    assert count["n"] == 3


def test_safe_formatter_immediately_tracks_secret_env_rotation(monkeypatch):
    """Cached secret regex invalidates immediately when env secrets are added or rotated."""
    import logging

    from app.logging_setup import SafeFormatter

    fmt = SafeFormatter("%(message)s")
    monkeypatch.setenv("V7_ROTATED_TEST_TOKEN", "first+secret/value 111")
    rec1 = logging.LogRecord("t", logging.INFO, __file__, 1, "raw=first+secret/value 111 enc=first%2Bsecret%2Fvalue%20111", (), None)
    out1 = fmt.format(rec1)
    assert "first+secret" not in out1
    assert "first%2Bsecret" not in out1

    # Rotating the env value must invalidate the snapshot cache on the very next call.
    monkeypatch.setenv("V7_ROTATED_TEST_TOKEN", "second+secret/value 222")
    rec2 = logging.LogRecord("t", logging.INFO, __file__, 1, "raw=second+secret/value 222 enc=second%2Bsecret%2Fvalue+222", (), None)
    out2 = fmt.format(rec2)
    assert "second+secret" not in out2
    assert "second%2Bsecret" not in out2


def test_analytics_service_caches_wal_setup_per_sqlite_file(tmp_path, monkeypatch):
    """AnalyticsService runs PRAGMA journal_mode=WAL once per DB inode instead of per connection."""
    from types import SimpleNamespace

    from service import analytics_service

    db_path = tmp_path / "analytics.db"
    monkeypatch.setenv("V7_STORAGE_BACKEND", "sqlite")
    monkeypatch.setenv("ANALYTICS_DB_PATH", str(db_path))
    analytics_service._WAL_INITIALIZED.clear()

    svc = analytics_service.AnalyticsService(settings=SimpleNamespace())
    assert len(analytics_service._WAL_INITIALIZED) == 1
    with svc._conn() as con:
        mode = con.execute("PRAGMA journal_mode;").fetchone()[0]
        assert str(mode).lower() == "wal"
    assert len(analytics_service._WAL_INITIALIZED) == 1


def test_phone_worker_completion_without_local_signal_skips_extra_poll(client, app, configured, monkeypatch):
    monkeypatch.setenv('V7_PHONE_INLINE_WAIT_MS', '5')
    fake_answer(monkeypatch, configured)
    monkeypatch.setattr(channel_worker, 'notify_job_done', lambda identifier: None)
    action = ET.fromstring(phone(client, app).data).find('Gather').get('action')
    monkeypatch.setattr(channel_worker, 'wake', lambda: channel_worker.process_one(configured, 'EXAMPLE'))
    response = phone(client, app, action, SpeechResult='When do you open?', Confidence='0.95')
    assert 'starting price' in response.text
    assert ET.fromstring(response.data).find('Redirect') is None
    assert not channel_worker._job_waiters


def test_waiter_capacity_and_duplicate_timeout_preserve_active_callbacks(monkeypatch):
    monkeypatch.setattr(channel_worker, '_job_waiters', {})
    monkeypatch.setattr(channel_worker, '_MAX_JOB_WAITERS', 2)
    first = channel_worker.register_job_waiter('job')
    retry = channel_worker.register_job_waiter('job')
    assert channel_worker.register_job_waiter('overflow') is None
    channel_worker.release_job_waiter('job', retry)
    other = channel_worker.register_job_waiter('other')
    channel_worker.notify_job_done('job')
    assert first.is_set() and not retry.is_set() and not other.is_set()
    channel_worker.release_job_waiter('other', other)
    assert not channel_worker._job_waiters

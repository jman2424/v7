"""Idle background work must stay quiet without delaying new customer messages."""
from threading import Event
import time

from service import channel_worker


def _start(app, monkeypatch, idle, pending):
    monkeypatch.setenv('V7_CHANNEL_WORKER', 'true')
    monkeypatch.setattr(app, 'testing', False)
    monkeypatch.setattr(channel_worker, '_threads', {})
    monkeypatch.setattr(channel_worker, '_last_checks', {})
    monkeypatch.setattr(channel_worker, '_IDLE_SECONDS', idle)
    monkeypatch.setattr(channel_worker, '_stop', Event())
    monkeypatch.setattr(channel_worker, '_wake_events', {lane: Event() for lane in ('phone', 'background')})
    monkeypatch.setattr(channel_worker, '_retention_thread', None)
    monkeypatch.setattr(channel_worker, 'run_retention', lambda container: 0)
    monkeypatch.setattr(channel_worker, 'run_pending', pending)
    channel_worker.start(app)
    return list(channel_worker._threads.values())


def _stop(threads):
    channel_worker._shutdown()
    for thread in threads:
        thread.join(5)
    assert not any(thread.is_alive() for thread in threads)


def test_idle_lane_is_checked_once_per_interval_not_once_per_thread(app, monkeypatch):
    checks = []
    threads = _start(app, monkeypatch, 0.5, lambda container, *, lane: checks.append(lane) or 0)
    try:
        time.sleep(0.25)
        checks.clear()  # Every thread checks once at startup.
        time.sleep(2)
        # Three phone threads share one check per interval: about 4, never about 12.
        assert 2 <= checks.count('phone') <= 5
        assert 2 <= checks.count('background') <= 5
    finally:
        _stop(threads)


def test_new_work_is_picked_up_at_once_while_idle(app, monkeypatch):
    queued, handled = [], Event()

    def pending(container, *, lane):
        if lane == 'phone' and queued:
            queued.pop()
            handled.set()
            return 1
        return 0

    threads = _start(app, monkeypatch, 60, pending)
    try:
        for _ in range(5):
            time.sleep(0.05)
            handled.clear()
            queued.append(1)
            channel_worker.wake()
            assert handled.wait(2)
    finally:
        _stop(threads)


def test_missed_work_is_still_found_without_a_wake(app, monkeypatch):
    queued, handled = [], Event()

    def pending(container, *, lane):
        if lane == 'background' and queued:
            queued.pop()
            handled.set()
            return 1
        return 0

    threads = _start(app, monkeypatch, 0.3, pending)
    try:
        time.sleep(0.1)
        queued.append(1)
        assert handled.wait(3)
    finally:
        _stop(threads)


def test_readiness_does_not_reload_the_catalogue_on_every_probe(app, client, monkeypatch):
    from routes import health_routes
    calls, broken = [], []

    def count():
        calls.append(1)
        if broken:
            raise RuntimeError('synthetic catalogue failure')
        return 1

    app.extensions.pop('v7_catalog_checked', None)
    monkeypatch.setattr(app.container.catalog, 'count_items', count)
    assert [client.get('/ready').status_code for _ in range(3)] == [200] * 3 and len(calls) == 1
    monkeypatch.setattr(health_routes, '_CATALOG_CHECK_SECONDS', 0)
    broken.append(1)
    assert client.get('/ready').status_code == 503
    # A failure is never remembered as healthy, and recovery shows on the next probe.
    monkeypatch.setattr(health_routes, '_CATALOG_CHECK_SECONDS', 300)
    app.extensions.pop('v7_catalog_checked', None)
    assert client.get('/ready').status_code == 503
    broken.clear()
    assert client.get('/ready').status_code == 200

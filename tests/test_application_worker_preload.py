"""Application mail worker must start in the serving process after Gunicorn preload."""
import os
from threading import Event

from service import ai_budget_worker, application_notifications, channel_worker


def test_application_worker_starts_after_preload_fork(app, monkeypatch):
    monkeypatch.setenv('V7_APPLICATION_WORKER', 'true')
    monkeypatch.setattr(app, 'testing', False)
    monkeypatch.setattr(application_notifications, '_thread', None)
    monkeypatch.setattr(application_notifications, '_pid', None)
    monkeypatch.setattr(application_notifications, '_stop', Event())
    monkeypatch.setattr(application_notifications, 'process_one', lambda container: False)
    application_notifications.start(app)
    master_pid = application_notifications._pid
    master_thread = application_notifications._thread
    assert master_pid == os.getpid()
    assert master_thread and master_thread.is_alive()

    worker_pid = master_pid + 1
    monkeypatch.setattr(os, 'getpid', lambda: worker_pid)
    # Threads do not survive fork; the serving process must start its own loop.
    application_notifications._thread = None
    response = app.test_client().get('/healthz')
    assert response.status_code == 200
    try:
        assert application_notifications._pid == worker_pid
        assert application_notifications._thread and application_notifications._thread.is_alive()
        application_notifications.start(app)
        assert application_notifications._thread.is_alive()
    finally:
        application_notifications._stop.set()
        if application_notifications._thread:
            application_notifications._thread.join(2)


def test_channel_and_budget_workers_restart_after_pid_change(app, monkeypatch):
    monkeypatch.setattr(app, 'testing', False)
    monkeypatch.setenv('V7_CHANNEL_WORKER', 'true')
    monkeypatch.setenv('V7_AI_BUDGET_WORKER', 'true')
    monkeypatch.setattr(channel_worker, 'run_pending', lambda container, *, lane: 0)
    monkeypatch.setattr(channel_worker, 'run_retention', lambda container: 0)
    monkeypatch.setattr(ai_budget_worker, 'run_once', lambda container: 0)
    channel_worker.start(app)
    ai_budget_worker.start(app)
    worker_pid = os.getpid() + 7
    monkeypatch.setattr(os, 'getpid', lambda: worker_pid)
    channel_worker._threads.clear()
    channel_worker._retention_thread = None
    ai_budget_worker._thread = None
    try:
        channel_worker.start(app)
        ai_budget_worker.start(app)
        assert channel_worker._pid == worker_pid
        assert any(thread.is_alive() for thread in channel_worker._threads.values())
        assert ai_budget_worker._pid == worker_pid
        assert ai_budget_worker._thread and ai_budget_worker._thread.is_alive()
    finally:
        channel_worker._shutdown()
        ai_budget_worker._stop.set()
        if ai_budget_worker._thread:
            ai_budget_worker._thread.join(2)

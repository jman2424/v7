"""Signed Resend delivery and recovery cases with synthetic mailboxes only."""

import json
from unittest.mock import Mock

import pytest

from connectors import business_email as email
from service import (
    business_operations as jobs,
    channel_delivery as policy,
    channel_worker as worker,
)
from tests.test_business_channel_providers import (
    configured as _configured,
    intake,
    received,
    signature,
    fake_answer,
)

configured = _configured


def callback(client, stage):
    body = json.dumps(
        {
            "type": "email." + stage,
            "data": {
                "from": "business@example.com",
                "email_id": "outgoing",
                "to": ["unrelated@example.net"],
            },
        }
    ).encode()
    return client.post("/channels/email/webhook", data=body, headers=signature(body))


@pytest.mark.parametrize(
    "stage,early", [("complained", True), ("bounced", False), ("suppressed", False)]
)
def test_failed_address_blocks_future_automation_for_only_bound_customer(
    client, configured, monkeypatch, stage, early
):
    intake(client)
    monkeypatch.setattr(email, "receive", lambda _: received())
    fake_answer(monkeypatch, configured)
    send = Mock(return_value="outgoing")
    monkeypatch.setattr(email, "send_reply", send)
    if early:
        assert callback(client, stage).status_code == 200
        assert not policy.held("EXAMPLE", "email", "visitor@example.net")
    assert worker.process_one(configured, "EXAMPLE")
    assert worker.process_one(configured, "EXAMPLE")
    if not early:
        assert callback(client, stage).status_code == 200
    assert policy.held("EXAMPLE", "email", "visitor@example.net") == stage
    assert not policy.held("OTHER", "email", "visitor@example.net")
    assert not policy.held("EXAMPLE", "email", "unrelated@example.net")
    callback(client, "delivered")
    ref = intake(client, email_id="12540000-1111-4111-8111-222233334444").json["reference"]
    worker.run_pending(configured, tenants=["EXAMPLE"])
    assert jobs.get("EXAMPLE", ref)["state"] == "needs_review"
    assert send.call_count == 1


def test_opt_out_prevents_previously_approved_auto_send(client, configured, monkeypatch):
    ref = intake(client).json["reference"]
    monkeypatch.setattr(email, "receive", lambda _: received())
    fake_answer(monkeypatch, configured)
    send = Mock(return_value="outgoing")
    monkeypatch.setattr(email, "send_reply", send)
    assert worker.process_one(configured, "EXAMPLE")
    policy.preference("EXAMPLE", "email", "visitor@example.net")
    assert worker.process_one(configured, "EXAMPLE")
    assert jobs.get("EXAMPLE", ref)["state"] == "needs_review"
    send.assert_not_called()


def test_opt_out_from_clean_body_does_not_call_ai(client, configured, monkeypatch):
    intake(client)
    monkeypatch.setattr(email, "receive", lambda _: received(text="Unsubscribe me please."))
    calls = fake_answer(monkeypatch, configured)
    assert worker.process_one(configured, "EXAMPLE")
    assert not calls and policy.held("EXAMPLE", "email", "visitor@example.net") == "opt_out"


@pytest.mark.parametrize("phase", ["receive", "send"])
def test_bounded_retry_survives_restart_without_redrafting(client, configured, monkeypatch, phase):
    ref = intake(client).json["reference"]
    failure = email.EmailTransportError("email_provider_unavailable")
    receive = Mock(side_effect=[failure, received()] if phase == "receive" else [received()])
    send = Mock(side_effect=[failure, "outgoing"] if phase == "send" else ["outgoing"])
    monkeypatch.setattr(email, "receive", receive)
    monkeypatch.setattr(email, "send_reply", send)
    calls = fake_answer(monkeypatch, configured)
    assert worker.process_one(configured, "EXAMPLE")
    if phase == "send":
        assert worker.process_one(configured, "EXAMPLE")
    assert not worker.process_one(configured, "EXAMPLE")
    job = jobs.get("EXAMPLE", ref)
    assert job["state"] == ("approved" if phase == "send" else "queued")
    with jobs.connection("EXAMPLE") as db:
        db.execute(
            "UPDATE business_operations SET lease_until=0 WHERE tenant=? AND id=?", ("EXAMPLE", ref)
        )
    worker.run_pending(configured, tenants=["EXAMPLE"])
    assert jobs.get("EXAMPLE", ref)["state"] == "completed"
    assert len(calls) == 1
    assert send.call_args_list[0].args[1] == send.call_args_list[-1].args[1]


def test_opt_out_question_does_not_permanently_suppress(client, configured, monkeypatch):
    ref = intake(client).json["reference"]
    monkeypatch.setattr(email, "receive", lambda _: received(text="How do I unsubscribe?"))
    calls = fake_answer(monkeypatch, configured)
    assert worker.process_one(configured, "EXAMPLE")
    assert not calls and not policy.held("EXAMPLE", "email", "visitor@example.net")
    assert jobs.get("EXAMPLE", ref)["state"] == "needs_review"

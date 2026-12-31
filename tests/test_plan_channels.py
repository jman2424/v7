"""Each plan includes a fixed set of customer channels, enforced on the server."""
import pytest

from service import agent_modules as modules, plan_catalog
from tests.test_agent_modules import policy
from tests.test_business_channel_providers import configured as _configured, owner

configured = _configured


@pytest.fixture(autouse=True)
def policy_environment(monkeypatch):
    monkeypatch.setenv('V7_AGENT_MODULE_POLICY_JSON', '{}')


def test_catalogue_lists_the_channels_of_each_plan():
    assert plan_catalog.get_plan('starter')['channels'] == ('web', 'whatsapp')
    assert plan_catalog.get_plan('business')['channels'] == ('web', 'email', 'whatsapp')
    assert plan_catalog.get_plan('scale')['channels'] == ('web', 'email', 'whatsapp', 'phone')


def test_a_business_without_a_tiered_plan_keeps_its_existing_channels():
    assert plan_catalog.includes_channel(None, 'phone')
    assert plan_catalog.includes_channel({'id': 'starter'}, 'whatsapp')
    assert not plan_catalog.includes_channel({'id': 'starter'}, 'email')
    assert not plan_catalog.includes_channel({'id': 'unknown'}, 'email')


@pytest.mark.parametrize('plan,email,phone', [('starter', False, False), ('business', True, False), ('scale', True, True)])
def test_email_and_phone_follow_the_plan_even_when_granted_and_enabled(configured, monkeypatch, plan, email, phone):
    storage = configured.storage
    policy(storage)
    monkeypatch.setattr('service.subscriptions.configured_plan', lambda _: plan_catalog.get_plan(plan))
    decisions = modules.decisions(storage, 'EXAMPLE', ('email', 'phone', 'quote'))
    assert decisions['email']['allowed'] is email and decisions['phone']['allowed'] is phone
    assert decisions['quote']['allowed']
    if not phone:
        assert decisions['phone']['reason'] == 'plan_not_allowed'


def test_deployment_policy_can_restrict_but_never_widen_a_plan(configured, monkeypatch):
    storage = configured.storage
    policy(storage)
    monkeypatch.setenv('V7_AGENT_MODULE_POLICY_JSON', '{"plans":{"phone":["starter","business","scale"]}}')
    monkeypatch.setattr('service.subscriptions.configured_plan', lambda _: plan_catalog.get_plan('starter'))
    assert not modules.allowed(storage, 'EXAMPLE', 'phone')


def test_owner_cannot_enable_a_channel_outside_the_plan(client, configured, monkeypatch):
    from service import business_channels as channels
    owner(client)
    monkeypatch.setattr('service.subscriptions.configured_plan', lambda _: plan_catalog.get_plan('starter'))
    ready = client.get('/admin/api/business-channels?tenant=EXAMPLE').json
    assert ready['channels']['email']['in_plan'] is False and ready['channels']['phone']['in_plan'] is False
    prefs = channels.settings(configured.storage, 'EXAMPLE')
    prefs['email'].update(enabled=True, privacy_confirmed=True)
    response = client.put('/admin/api/business-channels?tenant=EXAMPLE', json={'settings': prefs})
    assert response.status_code == 403 and response.json['error'] == 'channel_not_in_plan'
    assert not channels.active(configured.storage, 'EXAMPLE', 'email')


def test_whatsapp_status_explains_a_plan_without_whatsapp(client, configured, monkeypatch):
    from service import whatsapp_configuration as whatsapp
    billing = {'kind': 'tiered', 'plan': {'id': 'legacy', 'channels': ('web',)}, 'allowance': None, 'ai_processing_paused': False}
    monkeypatch.setattr(whatsapp, 'setup_billing', lambda *args, **kwargs: billing)
    monkeypatch.setattr('service.subscriptions.configured_plan', lambda _: {'id': 'legacy', 'channels': ('web',)})
    with client.application.app_context():
        codes = [row['code'] for row in whatsapp.setup_status(configured, 'EXAMPLE')['blockers']]
    assert 'whatsapp_not_in_plan' in codes and 'whatsapp_subscription_inactive' not in codes


@pytest.mark.parametrize(
    'plan,paused,allowed',
    [(None, False, False), ('starter', False, True), ('scale', True, False), ('scale', False, True)],
)
def test_internal_whatsapp_requires_an_unpaused_grant_but_no_stripe_contract(monkeypatch, plan, paused, allowed):
    from service import subscriptions

    monkeypatch.setattr(subscriptions, 'internal_business', lambda tenant: tenant == 'VERTEX')
    monkeypatch.setattr(subscriptions, 'plan_state', lambda _: {'active_plan': plan, 'whatsapp_paused': paused})

    def no_billing_lookup(_tenant):
        pytest.fail('An internal WhatsApp grant must not query a Stripe billing contract')

    monkeypatch.setattr(subscriptions, 'connection', no_billing_lookup)
    assert subscriptions.whatsapp_enabled('VERTEX') is allowed


def test_external_whatsapp_still_requires_the_paid_contract(monkeypatch):
    from contextlib import contextmanager
    from types import SimpleNamespace

    from service import subscriptions

    @contextmanager
    def empty_billing(_tenant):
        yield SimpleNamespace(execute=lambda *_: SimpleNamespace(fetchone=lambda: None))

    monkeypatch.setattr(subscriptions, 'internal_business', lambda _: False)
    monkeypatch.setattr(subscriptions, 'plan_state', lambda _: {'active_plan': 'scale', 'whatsapp_paused': False})
    monkeypatch.setattr(subscriptions, 'connection', empty_billing)
    monkeypatch.setattr(subscriptions, 'complimentary_plan', lambda _: None)
    assert not subscriptions.whatsapp_enabled('CLIENT')


def test_complimentary_scale_enables_whatsapp_without_a_stripe_contract(monkeypatch):
    from service import subscriptions

    monkeypatch.setattr(subscriptions, 'internal_business', lambda _: False)
    monkeypatch.setattr(subscriptions, 'complimentary_plan', lambda _: 'scale')
    monkeypatch.setattr(subscriptions, 'plan_state', lambda _: {'active_plan': 'scale', 'whatsapp_paused': False})

    def no_billing_lookup(_tenant):
        pytest.fail('Complimentary Scale must not require a Stripe platform contract')

    monkeypatch.setattr(subscriptions, 'connection', no_billing_lookup)
    assert subscriptions.whatsapp_enabled('CLIENT')


def test_owner_can_disable_one_channel_when_worker_is_offline(client, configured, monkeypatch):
    owner(client)
    path = '/admin/api/business-channels?tenant=EXAMPLE'
    prefs = client.get(path).json['settings']
    assert prefs['email']['enabled'] and prefs['phone']['enabled']
    monkeypatch.setenv('V7_CHANNEL_WORKER', 'false')
    prefs['phone']['enabled'] = False
    response = client.put(path, json={'settings': prefs})
    assert response.status_code == 200
    assert response.json['settings'] == prefs
    prefs['phone']['enabled'] = True
    assert client.put(path, json={'settings': prefs}).status_code == 409

"""Eligibility screening for accountancy and estate-agency applications."""
import json

import pytest

from service import business_applications as applications
from service.business_applications import screen_application
from service.tenant_service import TenantService
from tests.conftest import set_test_identity


def flags(description, **details):
    return screen_application({'business_name': details.get('business_name', 'Example Ltd'),
                               'website': details.get('website', ''),
                               'description': description})


@pytest.mark.parametrize('description', [
    'Chartered accountants for small limited companies',
    'We are an accountancy firm in Leeds',
    'Local accountant offering tax returns',
    'Accounting practice for sole traders',
    'Accountancy services and payroll',
])
def test_accountants_are_never_auto_approved(description):
    result = flags(description)
    assert result['decision'] == 'manual_review'
    assert 'accountancy' in result['flags']


@pytest.mark.parametrize('description', [
    'Independent estate agents covering north Manchester',
    'Estate agency for sales and lettings',
    'Letting agents for residential property',
    'Lettings agency with two high-street offices',
])
def test_estate_agents_are_never_auto_approved(description):
    result = flags(description)
    assert result['decision'] == 'manual_review'
    assert 'estate_agents' in result['flags']


@pytest.mark.parametrize('description', [
    'We manage customer accounts for a software product',
    'Account management for wholesale buyers',
    'Country estate venue for weddings and events',
    'Real estate photography for local agents',
    'Vehicle detailing and paint correction',
])
def test_ordinary_account_and_estate_wording_stays_clear(description):
    result = flags(description)
    assert result['decision'] == 'auto_approved'
    assert result['flags'] == []


def _enable_auto_screen(app):
    value = json.loads(applications._json(applications.DEFAULT_SETTINGS))
    value.update(intake_enabled=True, legal_review_completed=True, screening_mode='auto_screen')
    with applications.database(write=True) as db:
        applications._execute(db, 'INSERT INTO business_application_settings VALUES (1,?)',
                              (applications._json(value),))


def _apply(app, tenant, description):
    identity = {'id': tenant.lower(), 'email': tenant.lower() + '@example.test',
                'roles': ['business_owner'], 'tenant': tenant}
    with app.app_context():
        TenantService(app.container.storage).create_tenant(tenant, 'Synthetic company', owner=identity)
    client = app.test_client()
    with client.session_transaction() as state:
        set_test_identity(client, state, identity)
    response = client.post('/business-applications/current?tenant=' + tenant, json={
        'business_name': 'Synthetic company', 'website': '', 'description': description,
        'accepted_terms': True, 'policy_version': 'draft-2'})
    assert response.status_code == 201, response.json
    return response.json['application']['status']


def test_auto_screen_does_not_approve_accountants_or_estate_agents(app):
    _enable_auto_screen(app)
    assert _apply(app, 'CLEANSHop', 'Vehicle detailing and paint correction') == 'APPROVED'
    assert _apply(app, 'ACCOUNTANT', 'Chartered accountants for local firms') == 'PENDING_REVIEW'
    assert _apply(app, 'ESTATEAGENT', 'Independent estate agents in Bristol') == 'PENDING_REVIEW'

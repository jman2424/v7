"""Later schema readiness stays non-fatal and operator-only."""
from tests.conftest import set_test_identity
from service import schema_readiness


def test_schema_readiness_lists_later_migrations_without_stopping_startup(app):
    report = schema_readiness.inspect()
    ids = [row['id'] for row in report['migrations']]
    assert '20261231120000_included_ai_credit_and_trial.sql' in ids
    assert '20261224160000_staff_takeover.sql' in ids
    assert '20261031204333_business_applications.sql' in ids
    assert '20261115090000_channel_routes.sql' in ids
    assert '20261120131514_single_use_referrals.sql' in ids
    assert report['startup_fatal'] is False
    schema_readiness.log_boot_status(app.logger)


def test_schema_readiness_is_platform_admin_only(client, app):
    assert client.get('/admin/api/schema-readiness').status_code in {401, 403}
    owner = app.test_client()
    with owner.session_transaction() as state:
        set_test_identity(owner, state, {
            'id': 'owner', 'email': 'owner@example.test', 'roles': ['business_owner'], 'tenant': 'EXAMPLE',
        })
    assert owner.get('/admin/api/schema-readiness').status_code == 403
    admin = app.test_client()
    with admin.session_transaction() as state:
        set_test_identity(admin, state, {
            'id': 'admin', 'email': 'admin@example.test', 'roles': ['platform_admin'], 'tenant': 'EXAMPLE',
        })
    response = admin.get('/admin/api/schema-readiness')
    assert response.status_code == 200
    assert response.json['startup_fatal'] is False
    assert any(row['id'] == '20261231120000_included_ai_credit_and_trial.sql' for row in response.json['migrations'])

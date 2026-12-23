"""Model changes require two confirmations and stay tenant-scoped at execution."""
from unittest.mock import Mock
from datetime import date
import pytest
from service import model_settings, api_usage, usage_wallet, usage_currency
from tests.test_platform_security import platform as platform_fixture, login

platform = platform_fixture


@pytest.mark.parametrize('models,rates', [
    (('gpt-4o', 'gpt-4o-2024-08-06', 'gpt-4o-2024-11-20'), (2500, 1250, 10000)),
    (('gpt-4o-mini', 'gpt-4o-mini-2024-07-18'), (150, 75, 600)),
    (('gpt-4.1', 'gpt-4.1-2025-04-14'), (2000, 500, 8000)),
    (('gpt-4.1-mini', 'gpt-4.1-mini-2025-04-14'), (400, 100, 1600)),
])
def test_legacy_reply_models_and_receipts(models, rates, monkeypatch):
    from service import openai_completion
    monkeypatch.delenv('V7_MODEL_PRICING_JSON', raising=False)
    storage = Mock()
    for model in models:
        assert model not in model_settings.MODELS
        assert model not in {row['id'] for row in model_settings.options()}
        raw = {'model': model, 'generation': 'old', 'parameters': {'timeout_seconds': 17}}
        storage.read_json.return_value = raw.copy()
        saved = model_settings.document(storage, 'EXAMPLE')
        assert saved == raw
        assert model_settings.selected('EXAMPLE', storage) == 'gpt-6-luna'
        status = model_settings.parameter_status(storage, 'EXAMPLE')
        assert status['revision'] == model_settings.revision(raw)
        assert status['model'] == 'gpt-6-luna' and status['effective']['api'] == 'responses'
        options = model_settings.completion_options({'model': 'gpt-6-sol'}, purpose='planning', configuration=saved)
        provider = Mock()
        provider.responses.create.return_value = {}
        openai_completion.create(provider, options)
        sent = provider.responses.create.call_args.kwargs
        assert sent['model'] == 'gpt-6-luna' and sent['timeout'] == 17 and 'temperature' not in sent
        provider.chat.completions.create.assert_not_called()
        monkeypatch.setenv('OPENAI_MODEL', model)
        assert model_settings.default_model() == 'gpt-6-luna'
        assert model_settings.completion_options({'model': model}, purpose='rewriting')['model'] == 'gpt-6-luna'
        assert api_usage.RATES[model] == rates
        receipt = api_usage.completion_usage({'model': model, 'usage': {
            'prompt_tokens': 2, 'prompt_tokens_details': {'cached_tokens': 1}, 'completion_tokens': 1}},
            model, 'planning', 'completed')
        assert receipt['model'] == model and receipt['cost_nano_usd'] == sum(rates)


def test_reply_model_review_catalog(monkeypatch):
    from flask import Flask
    from werkzeug.exceptions import BadRequest
    from routes import model_settings_routes as routes

    storage = Mock()
    storage.read_json.side_effect = FileNotFoundError
    monkeypatch.setattr(routes, 'identity', lambda: ({'id': 'owner'}, 'EXAMPLE', storage))
    monkeypatch.setattr(routes, 'session', {})
    app = Flask(__name__)
    for model in model_settings.LEGACY_MODELS:
        with app.test_request_context(json={'model': model}), pytest.raises(BadRequest):
            routes.review()
    for model in model_settings.MODELS:
        with app.test_request_context(json={'model': model}):
            assert routes.review().json['model'] == model


def test_reply_model_defaults_and_supported_choices(monkeypatch):
    monkeypatch.delenv('OPENAI_MODEL', raising=False)
    assert model_settings.default_model() == 'gpt-6-luna'
    assert model_settings.MODELS == ('gpt-5.6-luna', 'gpt-5.6-terra', 'gpt-5.6-sol',
                                     'gpt-6-luna', 'gpt-6-sol', 'gpt-6-astra')
    for model in model_settings.MODELS:
        monkeypatch.setenv('OPENAI_MODEL', model)
        assert model_settings.default_model() == model
        assert model_settings.completion_options({'model': 'gpt-4o'}, purpose='rewriting',
            configuration={'model': model})['model'] == model
    assert model_settings.resolve_model('gpt-4o-mini-transcribe') == 'gpt-4o-mini-transcribe'
    monkeypatch.setenv('OPENAI_MODEL', 'gpt-4.1-mini-2025-04-14')
    assert model_settings.default_model() == model_settings.DEFAULT_MODEL
    monkeypatch.setenv('OPENAI_MODEL', 'gpt-4o-2024-11-20')
    assert model_settings.default_model() == 'gpt-6-luna'
    storage = Mock()
    storage.read_json.return_value = {'model': 'unknown'}
    with pytest.raises(ValueError, match='invalid_model_configuration'):
        model_settings.document(storage, 'EXAMPLE')


def request(client, method, path, csrf, **data):
    return client.open('/admin/api/ai-model'+path,method=method,json=data,headers={'X-CSRF-Token':csrf})


def test_model_change_requires_both_confirmations_and_applies_to_calls(platform, monkeypatch):
    monkeypatch.setattr(usage_currency, "gbp_rate", lambda: {
        "rate": 0.8, "date": date.today().isoformat(), "stale": False})
    app=platform[0]
    for tenant in ("ALPHA", "BETA"):
        usage_wallet.adjust(tenant, 500, "Test prepaid funding", "test-admin", "fund-" + tenant)
    client=app.test_client()
    csrf=login(client)
    assert request(client,'PUT','',csrf,token='unreviewed',confirm_and_save=True).status_code==409
    review=request(client,'POST','/review',csrf,model='gpt-6-sol')
    assert review.status_code==200
    token=review.json['token']
    assert request(client,'PUT','',csrf,token=token,confirm_and_save=True).status_code==409
    assert model_settings.selected('ALPHA',app.container.storage) is None
    assert request(client,'POST','/confirm',csrf,token=token).status_code==400
    confirm=request(client,'POST','/confirm',csrf,token=token,acknowledge_cost_and_responses=True)
    assert confirm.status_code==200
    final=confirm.json['token']
    assert model_settings.selected('ALPHA',app.container.storage) is None
    assert request(client,'PUT','',csrf,token=final).status_code==400
    assert request(client,'PUT','',csrf,token=final,confirm_and_save=True).status_code==200
    assert request(client,'PUT','',csrf,token=final,confirm_and_save=True).status_code==409
    assert model_settings.selected('ALPHA',app.container.storage)=='gpt-6-sol'
    assert model_settings.selected('BETA',app.container.storage) is None
    provider=Mock()
    provider.responses.create.return_value={'model':'gpt-6-sol','usage':{'input_tokens':5,'output_tokens':2}}
    with app.app_context():
        for purpose in ['planning','rewriting']:
            with api_usage.usage_context('ALPHA','web'):
                api_usage.tracked_completion(provider,purpose=purpose,model='gpt-4o-mini')
            assert provider.responses.create.call_args.kwargs['model']=='gpt-6-sol'
        with api_usage.usage_context('BETA','web'):
            api_usage.tracked_completion(provider,purpose='planning',model='gpt-4o-mini')
        assert provider.responses.create.call_args.kwargs['model']=='gpt-6-luna'
    assert client.put('/files/raw/ai_model.json',json={'model':'gpt-4o-mini'},headers={'X-CSRF-Token':csrf}).status_code==404


def test_model_change_auth_csrf_tenant_allowlist_and_stale_settings(platform):
    app=platform[0]
    client=app.test_client()
    assert client.post('/admin/api/ai-model/review',json={'model':'gpt-6-sol'}).status_code in {401,403}
    csrf=login(client)
    assert client.post('/admin/api/ai-model/review',json={'model':'gpt-6-sol'}).status_code==403
    assert request(client,'POST','/review?tenant=BETA',csrf,model='gpt-6-sol').status_code==403
    assert request(client,'POST','/review',csrf,model='unapproved-model').status_code==400
    review=request(client,'POST','/review',csrf,model='gpt-6-sol').json
    confirm=request(client,'POST','/confirm',csrf,token=review['token'],acknowledge_cost_and_responses=True).json
    app.container.storage.write_json('ALPHA','ai_model.json',{'model':'gpt-4o-mini','generation':'another-owner-change'})
    assert request(client,'PUT','',csrf,token=confirm['token'],confirm_and_save=True).status_code==409
    review=request(client,'POST','/review',csrf,model='gpt-6-sol').json
    with client.session_transaction() as state:
        change=state['model_change'];change['expires']=0;state['model_change']=change
    assert request(client,'POST','/confirm',csrf,token=review['token'],acknowledge_cost_and_responses=True).status_code==409


def test_usage_configuration_reports_selected_model(platform,monkeypatch):
    from service import usage_currency
    monkeypatch.setattr(usage_currency,'gbp_rate',lambda:None)
    app=platform[0]
    app.container.storage.write_json('ALPHA','ai_model.json',{'model':'gpt-6-sol','generation':'test'})
    client=app.test_client();login(client)
    config=client.get('/admin/api/api-usage').json['configuration']
    assert config['planning_model']==config['rewriting_model']=='gpt-6-sol'
    assert config['can_change_model'] is True
    assert [option['id'] for option in config['model_options']]==list(model_settings.MODELS)


def test_subscription_model_catalog_is_authenticated_and_tenant_scoped(platform):
    app=platform[0]
    client=app.test_client()
    assert client.get('/admin/api/ai-model').status_code in {401,403}
    login(client)
    result=client.get('/admin/api/ai-model')
    assert result.status_code==200
    assert result.json['tenant']=='ALPHA'
    assert [row['id'] for row in result.json['model_options']]==list(model_settings.MODELS)
    assert all(row['input_usd_per_million'] is not None for row in result.json['model_options'])
    assert client.get('/admin/api/ai-model?tenant=BETA').status_code==403


def test_owner_can_compare_models_before_activation_but_cannot_change_them(client,monkeypatch):
    from tests.test_business_access import owner
    owner(client)
    monkeypatch.setattr('service.tenant_access.activation',lambda tenant:{'active':False})
    result=client.get('/admin/api/ai-model')
    assert result.status_code==200
    assert result.json['can_change_model'] is False
    assert result.json['model_options']
    assert client.post('/admin/api/ai-model/review',json={'model':'gpt-6-sol'}).status_code==403

def test_staff_cannot_change_model(client,monkeypatch):
    from tests.test_business_access import owner, staff_login
    from service import usage_currency
    monkeypatch.setattr(usage_currency,'gbp_rate',lambda:None)
    owner(client)
    created=client.post('/admin/api/accounts',json={'email':'staff@testing.test','password':'Test-password-only-123','roles':['business_staff'],'permissions':['view_costs']})
    assert created.status_code==201
    client.post('/auth/logout')
    staff_login(client)
    assert client.get('/admin/api/api-usage').json['configuration']['can_change_model'] is False
    assert client.get('/admin/api/ai-model').status_code==403
    assert client.post('/admin/api/ai-model/review',json={'model':'gpt-6-sol'}).status_code==403


def test_model_selection_preserves_tenant_filename_case(tmp_path,monkeypatch):
    from retrieval.storage import Storage
    from service import analytics_db
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SECURITY_DB_PATH", str(tmp_path / "security.db"))
    monkeypatch.setattr(usage_currency, "gbp_rate", lambda: {
        "rate": 0.8, "date": date.today().isoformat(), "stale": False})
    usage_wallet.adjust("MixedCase", 500, "Test prepaid funding", "test-admin", "fund-mixed")
    monkeypatch.setattr(analytics_db,'DB_PATH',str(tmp_path/'usage.db'))
    storage=Storage('MixedCase')
    storage.tenant_dir('MixedCase').mkdir(parents=True)
    storage.write_json('MixedCase','ai_model.json',{'model':'gpt-6-sol'})
    provider=Mock()
    provider.responses.create.return_value={}
    with api_usage.usage_context('MixedCase','web'):
        api_usage.tracked_completion(provider,purpose='planning',model='gpt-4o-mini')
    assert provider.responses.create.call_args.kwargs['model']=='gpt-6-sol'

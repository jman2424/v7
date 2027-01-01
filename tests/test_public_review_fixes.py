"""Public copy for AI credit prices, eligibility and newer plan features."""

CHANNEL_SUMMARY = 'Every plan includes website chat and WhatsApp. Business adds email. Scale adds experimental phone calling.'
STALE_WHATSAPP = (
    'WhatsApp from Business',
    'Business adds WhatsApp',
    'website-only Starter',
    'WhatsApp is included from the Business plan',
    'email and WhatsApp from Business',
    'WhatsApp (Business+)',
)
CREDIT_SHARED_ONLY_WEB_WHATSAPP = (
    'shared across website and WhatsApp',
    'Shared across website and WhatsApp',
    'Website and WhatsApp share the credit balance',
)


def test_public_copy_uses_current_whatsapp_tier_and_included_credit(client):
    paths = (
        '/about',
        '/solutions/conversational-ai-platform',
        '/guides/getting-started',
        '/ai-usage-pricing',
        '/solutions/ai-chatbot-software',
        '/integrations',
        '/compare/v7-vs-live-chat',
        '/llms-full.txt',
        '/pricing',
        '/',
        '/faqs',
    )
    for path in paths:
        text = client.get(path).get_data(as_text=True)
        for stale in STALE_WHATSAPP:
            assert stale not in text, (path, stale)
        for stale in CREDIT_SHARED_ONLY_WEB_WHATSAPP:
            assert stale not in text, (path, stale)
    for path in (
        '/about',
        '/solutions/conversational-ai-platform',
        '/guides/getting-started',
        '/ai-usage-pricing',
        '/solutions/ai-chatbot-software',
        '/integrations',
        '/compare/v7-vs-live-chat',
        '/llms-full.txt',
    ):
        text = client.get(path).get_data(as_text=True)
        assert CHANNEL_SUMMARY in text, path
        assert 'WhatsApp on every plan; email from Business; experimental phone on Scale.' not in text, path
    about = client.get('/about').get_data(as_text=True)
    pricing = client.get('/pricing').get_data(as_text=True)
    usage = client.get('/ai-usage-pricing').get_data(as_text=True)
    assert 'Each plan includes monthly AI credit' in about
    assert '14-day trial includes £1' in about
    assert 'extra credit can be bought' in about
    assert 'Plans are billed monthly in GBP.' in about
    assert 'GBP monthly pricing.' not in about
    assert 'website chat' in about.lower()
    assert 'covers every channel the plan includes' in pricing
    assert 'covers every channel the plan includes' in usage
    faqs = client.get('/faqs')
    html = faqs.get_data(as_text=True)
    description = html.split('name="description" content="', 1)[1].split('"', 1)[0]
    assert len(description) <= 155
    assert 'included AI credit' in description
    assert '14-day trial' in description


def test_public_pages_explain_the_all_in_credit_price(client):
    pricing = client.get('/pricing').get_data(as_text=True)
    usage = client.get('/ai-usage-pricing').get_data(as_text=True)
    faqs = client.get('/faqs').get_data(as_text=True)
    for html in (pricing, usage, faqs):
        assert '£10 of credit for £10.36' in html
        assert '£25 of credit for £25.59' in html
        assert '£50 of credit for £50.97' in html
        assert 'nothing extra is added at checkout' in html.lower()
        assert 'whichever card' in html.lower()
        lowered = html.lower()
        assert 'zero markup' not in lowered
        assert 'at cost' not in lowered
        assert 'face value' not in lowered
    assert 'adds £5 of credit and costs £5.28' in usage
    assert '£10, £25 or £50 of credit each month' in usage
    assert '£10 of AI credit included each paid month' in pricing


def test_homepage_and_pricing_match_faq_auto_screening_wording(client):
    faq = 'Eligible businesses can be approved automatically when auto-screening is enabled; others wait for a personal review'
    stale = 'Eligible businesses can be approved automatically; others wait for a personal review'
    home = client.get('/').get_data(as_text=True)
    pricing = client.get('/pricing').get_data(as_text=True)
    assert faq in home
    assert faq in pricing
    assert stale not in home
    assert stale not in pricing
    for path in ('/llms.txt', '/llms-full.txt', '/about', '/faqs', '/guides/getting-started'):
        text = client.get(path).get_data(as_text=True)
        assert stale not in text, path


def test_acceptable_use_matches_accountancy_and_estate_agent_rules(client):
    html = client.get('/acceptable-use').get_data(as_text=True)
    assert 'Accountants and accountancy firms are not eligible' in html
    assert 'Estate agents' in html
    assert 'mortgage and other interest-bearing finance' in html
    assert 'professional services whose submitted details raise no policy flags' in html


def test_public_pages_show_takeover_connections_phone_handover_and_retail_features(client):
    integrations = client.get('/integrations').get_data(as_text=True)
    comparison = client.get('/compare/v7-vs-live-chat').get_data(as_text=True)
    website = client.get('/solutions/website-chatbot').get_data(as_text=True)
    faqs = client.get('/faqs').get_data(as_text=True)
    home = client.get('/').get_data(as_text=True)
    for html in (integrations, comparison, website, faqs, home):
        assert 'take over' in html.lower()
        assert 'Business and Scale' in html
    assert 'own Twilio' in integrations
    assert 'own Resend' in integrations
    assert 'does not buy numbers' in integrations
    assert 'experimental' in integrations.lower()
    assert 'team number' in integrations
    assert 'browser' in integrations.lower()
    assert 'delivery' in website.lower()
    assert 'offers' in website.lower()
    assert 'Instagram and Messenger' not in integrations
    assert 'Messenger pilot' not in integrations

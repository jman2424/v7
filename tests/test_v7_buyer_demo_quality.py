"""Regression tests covering all 20 buyer demo issues for the V7 marketing agent."""
import re
from dataclasses import replace
from types import SimpleNamespace

import pytest

from handlers.handler_v7 import MessageHandlerV7
from service import subscriptions


def _make_vertex_handler(client, monkeypatch):
    monkeypatch.delenv('OPENAI_API_KEY', raising=False)
    monkeypatch.setattr(subscriptions, 'internal_business', lambda tenant: tenant == 'VERTEX')
    monkeypatch.setattr(
        client.application.container,
        'settings',
        replace(client.application.container.settings, BASE_URL='https://vertex-seven.com'),
    )
    handler = MessageHandlerV7(SimpleNamespace())
    handler.tenant_key = 'VERTEX'

    def unexpected(*args, **kwargs):
        raise AssertionError('Deterministic buyer demo answer must not fall back to model or stale FAQ')

    monkeypatch.setattr(handler, '_grounded_answer', unexpected)
    return handler


def _ask(handler, message, session=None):
    return handler.handle(message, SimpleNamespace(tenant='VERTEX', channel='web'), session or {})


def test_01_states_staff_takeover_with_its_plans_and_limits(client, monkeypatch):
    with client.application.app_context():
        handler = _make_vertex_handler(client, monkeypatch)
        res = _ask(handler, 'Can my receptionist join the same chat and take over live?')
        assert res['reply'].startswith('Yes — on Business and Scale')
        assert 'On Starter: not included' in res['reply'] and 'within 24 hours' in res['reply']
        assert 'contact details' in res['reply'] or 'callback request' in res['reply']
        assert res['actions'] == [{
            'type': 'navigate',
            'label': 'Contact Vertex Seven',
            'url': 'https://vertex-seven.com/contact',
        }]


def test_02_recommends_starter_for_two_person_website_only_plumber(client, monkeypatch):
    with client.application.app_context():
        handler = _make_vertex_handler(client, monkeypatch)
        res = _ask(handler, 'I run a two-person plumbing business and only want website enquiries. Which plan fits?')
        assert res['reply'].startswith('Starter (£99/month')
        assert 'website chat' in res['reply']
        assert 'Choose Business' not in str(res.get('actions'))
        assert res['actions'] == [{
            'type': 'navigate',
            'label': 'Apply for V7',
            'url': 'https://vertex-seven.com/console/?apply=1',
        }]


def test_03_and_04_whatsapp_and_phone_consistent_without_contradictions(client, monkeypatch):
    with client.application.app_context():
        handler = _make_vertex_handler(client, monkeypatch)
        res = _ask(handler, 'Does Business include WhatsApp and which plan includes phone calls?')
        reply = res['reply'].lower()
        assert 'business includes website chat, email and whatsapp' in reply
        assert 'scale includes website chat, email, whatsapp and phone (experimental)' in reply
        assert 'only planned for scale' not in reply
        assert 'not offered on any public plan' not in reply


def test_05_scale_is_open_and_explains_apply_vs_pay(client, monkeypatch):
    with client.application.app_context():
        handler = _make_vertex_handler(client, monkeypatch)
        res = _ask(handler, 'Is Scale closed or open, and do I pay when I apply?')
        assert res['reply'].startswith('All three plans — Starter (£99/month), Business (£199/month) and Scale (£349/month) — are open')
        assert 'no payment' in res['reply'].lower()
        assert 'approval' in res['reply'].lower()
        assert res['actions'] == [{
            'type': 'navigate',
            'label': 'Apply for V7',
            'url': 'https://vertex-seven.com/console/?apply=1',
        }]


def test_06_answers_keeping_existing_business_number(client, monkeypatch):
    with client.application.app_context():
        handler = _make_vertex_handler(client, monkeypatch)
        standalone = _ask(handler, 'Can I keep my existing business phone number?')
        assert standalone['reply'].startswith('Yes — you can keep and bring your own business phone number')
        assert 'separate' in standalone['reply'].lower()
        combined = _ask(handler, 'Which channels are included and can I keep my existing business number?')
        assert 'keep and bring your own business phone number' in combined['reply']
        assert 'Business includes website chat, email and whatsapp' in combined['reply']


def test_07_direct_no_affordability_answer_for_100_gbp_starter(client, monkeypatch):
    with client.application.app_context():
        handler = _make_vertex_handler(client, monkeypatch)
        res = _ask(handler, 'Does £100 cover Starter with paid AI replies?')
        assert res['reply'].startswith('No — £100 does not cover Starter with paid AI replies.')
        assert '£99/month' in res['reply'] and '£10' in res['reply'] and '£109.36' in res['reply']
        assert res['actions'] == [{
            'type': 'navigate',
            'label': 'Apply for V7',
            'url': 'https://vertex-seven.com/console/?apply=1',
        }]


def test_08_explains_what_works_without_ai_credit(client, monkeypatch):
    with client.application.app_context():
        handler = _make_vertex_handler(client, monkeypatch)
        res = _ask(handler, 'What works without AI credit if my balance runs out?')
        assert 'paid AI replies pause automatically' in res['reply']
        assert 'no automatic overage' in res['reply'].lower()
        assert 'saved business knowledge' in res['reply'].lower()
        assert res['actions'][0]['url'] == 'https://vertex-seven.com/ai-usage-pricing'


def test_09_spending_cap_never_triggers_catalog_search(client, monkeypatch):
    with client.application.app_context():
        handler = _make_vertex_handler(client, monkeypatch)
        question = 'How do I stay within £10 for around 50 enquiries?'
        assert handler._looks_like_product_query(question) is False
        res = _ask(handler, question)
        assert res['reply'].startswith('A £10 limit is just short: the smallest prepaid pack is £10 of credit for £10.36')
        assert 'automatic recharge turned off' in res['reply'].lower()
        assert 'no automatic overage' in res['reply'].lower()
        assert res['actions'][0]['url'] == 'https://vertex-seven.com/ai-usage-pricing'


def test_10_explains_boiler_quote_enquiry_capture_clearly(client, monkeypatch):
    with client.application.app_context():
        handler = _make_vertex_handler(client, monkeypatch)
        res = _ask(handler, 'Can it collect a boiler quote enquiry for my plumbing business?')
        assert res['reply'].startswith('Yes — once you turn on quote')
        assert 'name, contact details and job' in res['reply'].lower()
        assert 'Sales & Customers' in res['reply']
        assert 'follow up' in res['reply'].lower()
        assert 'refund' not in res['reply'].lower()
        assert res['actions'] == [{
            'type': 'navigate',
            'label': 'See quote walkthrough',
            'url': 'https://vertex-seven.com/#enquiry-example',
        }]


def test_11_quote_form_example_points_to_walkthrough_honestly(client, monkeypatch):
    with client.application.app_context():
        handler = _make_vertex_handler(client, monkeypatch)
        res = _ask(handler, 'Can you show me a quote-form example I can try?')
        assert 'isn’t an interactive quote form' in res['reply']
        assert 'From a question to a quote request' in res['reply']
        assert 'walkthrough' in res['reply'].lower()
        assert res['actions'] == [{
            'type': 'navigate',
            'label': 'See quote walkthrough',
            'url': 'https://vertex-seven.com/#enquiry-example',
        }]


def test_12_handoff_to_vertex_seven_returns_clickable_contact_button(client, monkeypatch):
    with client.application.app_context():
        handler = _make_vertex_handler(client, monkeypatch)
        res = _ask(handler, 'How do I talk to someone at Vertex Seven?')
        assert 'info@vertex-seven.com' in res['reply']
        assert res['actions'] == [{
            'type': 'navigate',
            'label': 'Contact Vertex Seven',
            'url': 'https://vertex-seven.com/contact',
        }]


def test_13_honours_one_sentence_brevity_request(client, monkeypatch):
    with client.application.app_context():
        handler = _make_vertex_handler(client, monkeypatch)
        res = _ask(handler, 'In one sentence, does £100 cover Starter with paid AI replies?')
        assert '\n\n' not in res['reply']
        assert res['reply'] == 'No — £100 does not cover Starter with paid AI replies.'
        plans_brief = _ask(handler, 'Give me your pricing plans in one sentence.')
        assert '\n\n' not in plans_brief['reply']
        assert '£99/month' in plans_brief['reply'] and 'discount' not in plans_brief['reply'].lower()


def test_14_and_15_wordpress_plain_english_without_repetition(client, monkeypatch):
    with client.application.app_context():
        handler = _make_vertex_handler(client, monkeypatch)
        res = _ask(handler, "I don't know how to edit WordPress. How do I add this to my website?")
        reply = res['reply']
        assert reply.startswith('You can paste one short chat script from your V7 workspace into WordPress')
        assert 'approved-origin' not in reply.lower()
        assert 'embed snippet' not in reply.lower()
        assert 'owner guides' in reply.lower()
        assert res['actions'][0]['url'] == 'https://vertex-seven.com/console/?apply=1'


def test_16_explains_manual_refresh_for_website_price_changes(client, monkeypatch):
    with client.application.app_context():
        handler = _make_vertex_handler(client, monkeypatch)
        res = _ask(handler, 'Does it pick up website changes automatically if I update my prices?')
        assert res['reply'].startswith('No — a public website import does not pick up website changes automatically.')
        assert 'refresh' in res['reply'].lower()
        assert 'Data Sources & Sync' in res['reply']
        assert '£100' not in res['reply']


def test_17_explains_how_to_fix_wrong_price_without_upselling_assistance(client, monkeypatch):
    with client.application.app_context():
        handler = _make_vertex_handler(client, monkeypatch)
        res = _ask(handler, 'What do I do if it quotes the wrong price?')
        assert 'Catalogue / Services' in res['reply']
        assert 'FAQ' in res['reply']
        assert 'Test your assistant' in res['reply']
        assert '£100' not in res['reply']


def test_18_and_19_explains_cancellation_timing_and_unused_credit(client, monkeypatch):
    with client.application.app_context():
        handler = _make_vertex_handler(client, monkeypatch)
        res = _ask(handler, 'If I cancel, when does the widget stop working and what happens to my unused credit?')
        reply = res['reply']
        assert 'end of your current paid billing period' in reply
        assert 'unused prepaid ai credit' in reply.lower()
        assert 'not refunded at our discretion' in reply.lower()
        assert 'statutory rights' in reply.lower()
        assert res['actions'] == [{
            'type': 'navigate',
            'label': 'AI usage & credit terms',
            'url': 'https://vertex-seven.com/ai-usage-pricing',
        }]


def test_20_free_option_links_directly_to_live_demo(client, monkeypatch):
    with client.application.app_context():
        handler = _make_vertex_handler(client, monkeypatch)
        res = _ask(handler, 'Is there a free option I can try first?')
        assert 'live V7 assistant' in res['reply']
        assert res['actions'] == [{
            'type': 'navigate',
            'label': 'Try the live demo',
            'url': 'https://vertex-seven.com/#demo',
        }]


def test_21_eight_staff_recommends_scale_not_starter(client, monkeypatch):
    with client.application.app_context():
        handler = _make_vertex_handler(client, monkeypatch)
        # Spelled-out number word ("eight staff"), even with website-only preference.
        res = _ask(handler, 'I have eight staff and only want website chat. Which plan fits?')
        assert res['reply'].startswith('Scale (£349/month')
        assert '8 staff' in res['reply']
        assert 'Starter only supports 2 staff accounts' in res['reply']
        assert res['actions'] == [{
            'type': 'navigate',
            'label': 'Apply for V7',
            'url': 'https://vertex-seven.com/console/?apply=1',
        }]
        # Multi-turn follow-up remembers staff count from earlier message.
        followup = _ask(handler, 'Which plan should I pick?', {
            'conversation_history': [{'role': 'user', 'content': 'We have four staff across two locations.'}],
        })
        assert followup['reply'].startswith('Business (£199/month')
        assert followup['actions'][0]['url'] == 'https://vertex-seven.com/console/?apply=1'


def test_22_five_pound_hard_limit_states_no_credit_pack_available(client, monkeypatch):
    with client.application.app_context():
        handler = _make_vertex_handler(client, monkeypatch)
        res = _ask(handler, '£5 is my hard limit for AI credit. What can I buy?')
        assert res['reply'].startswith('No — you cannot buy a prepaid AI credit pack within a £5 limit.')
        assert '£10' in res['reply']
        assert 'standalone starting pack' in res['reply']
        assert res['actions'] == [{
            'type': 'navigate',
            'label': 'AI usage & credit terms',
            'url': 'https://vertex-seven.com/ai-usage-pricing',
        }]


def test_23_combined_boiler_quote_callback_and_receptionist_takeover(client, monkeypatch):
    with client.application.app_context():
        handler = _make_vertex_handler(client, monkeypatch)
        # Even if callback/quote actions are enabled on the marketing tenant, capability questions must be answered.
        handler.sales_actions = {'callback': {'enabled': True}, 'quote': {'enabled': True}}
        res = _ask(
            handler,
            'Can it take a boiler quote request for a callback, and could a receptionist join the chat?',
        )
        assert 'once you turn on quote or callback requests' in res['reply']
        assert 'Sales & Customers' in res['reply']
        assert 'on Business and Scale your team can take over the chat' in res['reply']
        assert res['actions'][0]['url'] == 'https://vertex-seven.com/#enquiry-example'


def test_24_asking_for_a_person_returns_clickable_contact_button(client, monkeypatch):
    with client.application.app_context():
        handler = _make_vertex_handler(client, monkeypatch)
        handler.sales_playbook['handoff_message'] = 'Use the email link to reach our team.'
        for prompt in ['Talk to a person', 'I want to speak to a human', 'Can I talk to someone?']:
            res = _ask(handler, prompt)
            assert res['intent'] == 'human_handoff'
            assert 'Contact Vertex Seven button below' in res['reply']
            assert 'email link' not in res['reply'].lower()
            assert res['actions'] == [{
                'type': 'navigate',
                'label': 'Contact Vertex Seven',
                'url': 'https://vertex-seven.com/contact',
            }]


def test_25_natural_additive_and_corrected_team_sizes(client, monkeypatch):
    with client.application.app_context():
        handler = _make_vertex_handler(client, monkeypatch)
        for prompt in [
            "We're a team of eight — what do we need?",
            'Six plumbers and two office staff, can Starter work?',
            'Me and 7 engineers, which plan fits?',
        ]:
            res = _ask(handler, prompt)
            assert res['reply'].startswith('Scale (£349/month'), prompt
            assert res['actions'][0]['url'] == 'https://vertex-seven.com/console/?apply=1'

        # Latest correction overrides earlier smaller team size.
        corrected = _ask(
            handler,
            'Actually we have 8 staff, not 2. Which plan should I pick?',
            {'conversation_history': [{'role': 'user', 'content': 'We are a 2-person business.'}]},
        )
        assert corrected['reply'].startswith('Scale (£349/month')

        # Over-15 team cannot be squeezed into Scale — routes honestly to Contact Vertex Seven.
        enterprise = _ask(handler, 'We have 25 employees across 20 branches. Which plan fits?')
        assert 'None of our three standard public plans' in enterprise['reply']
        assert enterprise['actions'] == [{
            'type': 'navigate',
            'label': 'Contact Vertex Seven',
            'url': 'https://vertex-seven.com/contact',
        }]

        # Solo plumber still fits Starter and goes to Apply for V7.
        solo = _ask(handler, 'Just me, solo plumber, website chat only. Which plan fits?')
        assert solo['reply'].startswith('Starter (£99/month')
        assert solo['actions'][0]['url'] == 'https://vertex-seven.com/console/?apply=1'


def test_26_stale_faq_sanitizer_and_llm_consistency_guardrails(client, monkeypatch):
    from service import platform_offer_knowledge as pok
    monkeypatch.setattr(subscriptions, 'internal_business', lambda tenant: tenant == 'VERTEX')
    with client.application.app_context():
        monkeypatch.setattr(
            client.application.container,
            'settings',
            replace(client.application.container.settings, BASE_URL='https://vertex-seven.com'),
        )
        # 1) Stale FAQ / website knowledge / handoff message are stripped before reaching the LLM.
        dirty_knowledge = {
            'faq:stale1': {'q': 'WhatsApp?', 'a': 'WhatsApp is planned for Scale, which is coming soon.'},
            'faq:stale2': {'q': 'Takeover?', 'a': 'Your receptionist can join the same chat.'},
            'faq:good': {'q': 'Hours?', 'a': 'We reply by email Monday to Friday.'},
        }
        clean_k, clean_pb = pok.sanitize_platform_knowledge(
            'VERTEX',
            dirty_knowledge,
            {'handoff_message': 'Use the email link to contact our team.'},
        )
        assert 'faq:stale1' not in clean_k and 'faq:stale2' not in clean_k and 'faq:good' in clean_k
        assert 'email link' not in clean_pb['handoff_message'].lower()

        destinations = pok.public_destinations('VERTEX', [])

        # 2) LLM recommending Starter for 8 staff is caught and replaced with Scale + Apply for V7.
        fixed_reply, fixed_actions = pok.enforce_platform_reply(
            'VERTEX',
            'Which plan should we use?',
            'I recommend Starter (£99/month), though Starter only supports 2 staff accounts.',
            [{'type': 'navigate', 'label': 'Choose Starter', 'url': 'https://vertex-seven.com/console/subscription?plan=starter'}],
            [{'role': 'user', 'content': 'We are a team of eight staff.'}],
            destinations,
        )
        assert fixed_reply.startswith('Scale (£349/month')
        assert fixed_actions == [{'type': 'navigate', 'label': 'Apply for V7', 'url': 'https://vertex-seven.com/console/?apply=1'}]

        # 3) Promising takeover without its plan, or denying it, is corrected.
        no_takeover, no_takeover_actions = pok.enforce_platform_reply(
            'VERTEX',
            'Can staff join?',
            'Yes, your receptionist can join the same chat window.',
            [],
            [],
            destinations,
        )
        assert no_takeover.startswith('On Business and Scale, your staff can take over')
        denied, _ = pok.enforce_platform_reply(
            'VERTEX', 'Can staff join?', 'V7 does not offer live chat takeover.', [], [], destinations)
        assert denied == no_takeover
        stale = {'faq:1': 'V7 does not offer live chat takeover.', 'faq:2': 'Staff can take over a chat on Business.'}
        assert list(pok.sanitize_platform_knowledge('VERTEX', stale)[0]) == ['faq:2']
        assert no_takeover_actions[0]['url'] == 'https://vertex-seven.com/contact'

        # 4) LLM ignoring £5 AI credit hard limit is caught and corrected.
        cap_reply, cap_actions = pok.enforce_platform_reply(
            'VERTEX',
            '£5 is my hard limit for AI credit.',
            'Prepaid credit packs are £10, £25 and £50.',
            [],
            [],
            destinations,
        )
        assert cap_reply.startswith('No — you cannot buy a prepaid AI credit pack within a £5 limit.')
        assert cap_actions[0]['url'] == 'https://vertex-seven.com/ai-usage-pricing'

        answer = "You can customise your widget colours in the workspace."
        assert pok.enforce_platform_reply(
            'VERTEX', 'Can I customise widget colours?', answer, [],
            [{'role': 'user', 'content': '\u00a35 is my hard limit for AI credit.'}], destinations,
        ) == (answer, [])

        refund = 'Contact the team about a billing correction.'
        assert pok.enforce_platform_reply(
            'VERTEX', 'How do I dispute an AI credit charge?', refund, [],
            [{'role': 'user', 'content': '\u00a35 is my hard limit for AI credit.'}], destinations,
        ) == (refund, [])

        # 5) LLM mentioning phantom email link or info@vertex-seven.com gets real Contact button,
        #    and sign-in-walled Choose Starter button is upgraded to Apply for V7 for new buyers.
        healed_reply, healed_actions = pok.enforce_platform_reply(
            'VERTEX',
            'How do I start and speak to someone?',
            'Email info@vertex-seven.com or use the email link to reach us.',
            [{'type': 'navigate', 'label': 'Choose Starter', 'url': 'https://vertex-seven.com/console/subscription?plan=starter'}],
            [],
            destinations,
        )
        assert 'email link' not in healed_reply.lower()
        urls = [a['url'] for a in healed_actions]
        assert 'https://vertex-seven.com/contact' in urls
        assert 'https://vertex-seven.com/console/?apply=1' in urls
        assert not any('/console/subscription?plan=' in u for u in urls)


def test_27_token_reduction_and_scannable_reply_polish():
    from service import grounded_conversation as gc

    # 1) bounded_knowledge strips empty/bloat fields & collapses spaces while preserving explicit in_stock=None.
    raw = {
        'product:1': {
            'name': 'Boiler   Service',
            'price': 99,
            'in_stock': None,
            'empty_str': '',
            'empty_list': [],
            'empty_dict': {},
            'none_field': None,
        },
        'empty:record': {},
    }
    compacted = gc.bounded_knowledge(raw)
    assert 'empty:record' not in compacted
    item = compacted['product:1']
    assert item['name'] == 'Boiler Service'
    assert 'in_stock' in item and item['in_stock'] is None
    assert 'empty_str' not in item and 'empty_list' not in item and 'empty_dict' not in item and 'none_field' not in item

    # 2) history_rows preserves user detail while capping verbose assistant turns to reduce input tokens.
    hist = gc.history_rows([
        {'role': 'user', 'content': 'u' * 900},
        {'role': 'assistant', 'content': 'a' * 1100},
    ])
    assert len(hist[0]['content']) == 900
    assert len(hist[1]['content']) == 600

    # 3) _polish_scannable_reply strips hollow AI filler openers and excessive blank lines.
    polished = gc._polish_scannable_reply(
        "Great question! Sure, I'd be happy to help with that. Starter is £99/month.\n\n\n\n• Website chat included."
    )
    assert polished == 'Starter is £99/month.\n\n• Website chat included.'


def test_real_buyer_phrasings_return_direct_answers_and_actions(client, monkeypatch):
    cases = [
        (
            'A customer asks about a broken boiler at 10pm. Can the bot collect their postcode '
            'and phone number for a quote, and where do I see the request the next morning?',
            ('Yes', 'postcode', 'Sales & Customers', 'nothing is booked'),
            '/#enquiry-example',
        ),
        (
            'Can I get a callback from a person at Vertex Seven? Please give me a button to reach the team.',
            ('Contact Vertex Seven', 'ask for a callback'),
            '/contact',
        ),
        (
            'My budget is £100 total this month, including AI replies. Is that enough? Keep it to one sentence.',
            ('No', '£100', '£109.36'),
            '/console/?apply=1',
        ),
        (
            'Can I use Starter and a £10 top-up on a £100 first-month budget? Just yes or no, with the total.',
            ('No', '£100', '£109.36'),
            '/console/?apply=1',
        ),
        (
            'Could I top up just £5 once for AI replies, and what does the widget do if my balance runs out?',
            ('No', '£5', '£10', 'paid AI', 'pause', 'saved business knowledge'),
            '/ai-usage-pricing',
        ),
        (
            'If I run out of paid AI credit, can the bot still answer from my saved FAQs?',
            ('pause', 'saved business knowledge', 'FAQs'),
            '/ai-usage-pricing',
        ),
        (
            'All eight of our staff need their own login. We only want website chat. Which is the cheapest plan that fits?',
            ('Scale (£349/month', '8 staff', 'Business supports 5'),
            '/console/?apply=1',
        ),
        (
            "I only have one site. I need email and web chat, not WhatsApp. What's the cheapest plan for me?",
            ('Business (£199/month', 'cheapest plan', 'You do not need to connect WhatsApp'),
            '/console/?apply=1',
        ),
        (
            "I just need to collect email addresses in website chat, not WhatsApp. What's the cheapest plan for me?",
            ('Starter (£99/month', 'website chat'),
            '/console/?apply=1',
        ),
        (
            'If I change a price on my public website, does the widget pick it up automatically? '
            'If it quoted an old price, how do I fix that?',
            ('No', 'Catalogue / Services', 'FAQs', 'Test your assistant'),
            '/contact',
        ),
    ]
    with client.application.app_context():
        handler = _make_vertex_handler(client, monkeypatch)
        for prompt, expected, path in cases:
            res = _ask(handler, prompt)
            for phrase in expected:
                assert phrase in res['reply'], (prompt, res['reply'], phrase)
            assert res['actions'][0]['url'] == 'https://vertex-seven.com' + path, prompt
            if 'one sentence' in prompt or 'yes or no' in prompt:
                assert '\n' not in res['reply'], prompt


def test_public_chat_route_keeps_mixed_buyer_questions_on_track(client, app, monkeypatch):
    monkeypatch.setattr(subscriptions, 'internal_business', lambda tenant: tenant == 'EXAMPLE')
    monkeypatch.setattr(
        app.container, 'settings',
        replace(app.container.settings, PLATFORM_MARKETING_TENANT='EXAMPLE', BASE_URL='https://vertex-seven.com'),
    )
    questions = [
        ('We have 2 staff and only want website chat. Which plan fits?', 'Starter (£99/month', '/console/?apply=1'),
        ('All eight of our staff need their own login now. Which is the cheapest plan that fits?',
         'Scale (£349/month', '/console/?apply=1'),
        ('Can I get a callback from a person at Vertex Seven? Please give me a button to reach the team.',
         'ask for a callback', '/contact'),
        ('Could someone from Vertex Seven ring me so I can check this before applying?',
         'ask for a callback', '/contact'),
        ("I only have one site. I need email and web chat, not WhatsApp. What's the cheapest plan for me?",
         'Business (£199/month', '/console/?apply=1'),
        ('Can the widget ask for a phone number and postcode for a quote, and where is it saved?',
         'Sales & Customers', '/#enquiry-example'),
    ]
    token = None
    for prompt, phrase, path in questions:
        payload = {'tenant': 'EXAMPLE', 'message': prompt}
        if token:
            payload['conversation_token'] = token
        response = client.post('/chat_api', json=payload)
        assert response.status_code == 200, response.json
        assert phrase in response.json['reply'], (prompt, response.json)
        assert response.json['actions'][0]['url'] == 'https://vertex-seven.com' + path
        token = response.json['conversation_token']
        assert token


@pytest.mark.parametrize(('question', 'lead', 'details', 'path'), [
    ('We need website chat and email handling. How much is my first month with a £10 AI top-up?',
     'Business is £199/month', '£209.36', '/console/?apply=1'),
    ('What would the first month cost for website chat at 3 locations, including £10 AI credit?',
     'Business is £199/month', '£209.36', '/console/?apply=1'),
    ('I need 8 staff accounts for website chat. Would a £200 first month budget cover it with paid AI replies?',
     'No — £200 does not cover Scale', '£359.36', '/console/?apply=1'),
    ('How much is my first month on Starter if I need 8 staff accounts, with £10 AI credit?',
     'Scale is £349/month', 'Starter does not meet the needs you listed', '/console/?apply=1'),
    ('I only need website chat. How much is my first month on Starter with £25 AI credit?',
     'Starter is £99/month', '£124.59', '/console/?apply=1'),
    ('Can I buy phone calls or WhatsApp today? What is the first month for just website chat at 3 locations?',
     'Business is £199/month', '£209.36', '/console/?apply=1'),
    ('I only need website chat and email handling. What is the first-month cost with £10 AI credit?',
     'Business is £199/month', '£209.36', '/console/?apply=1'),
    ('We need 20 staff accounts and website chat. How much is the first month including a £10 AI top-up?',
     'None of our three standard public plans covers 20 staff accounts', 'Contact the Vertex Seven team', '/contact'),
])
def test_first_month_quote_matches_the_buyers_requirements(client, monkeypatch, question, lead, details, path):
    with client.application.app_context():
        response = _ask(_make_vertex_handler(client, monkeypatch), question)
    assert response['reply'].startswith(lead)
    assert details in response['reply']
    assert response['actions'][0]['url'] == 'https://vertex-seven.com' + path


def test_price_followup_uses_later_requirements_not_the_earlier_plan_name(client, monkeypatch):
    with client.application.app_context():
        response = _ask(_make_vertex_handler(client, monkeypatch),
                        'What would the first month cost with £10 AI credit?', {
                            'conversation_history': [
                                {'role': 'user', 'content': 'I was looking at Starter.'},
                                {'role': 'user', 'content': 'We actually need three locations.'},
                            ],
                        })
    assert response['reply'].startswith('Business is £199/month')
    assert '£209.36' in response['reply']


def test_later_channel_requirement_can_expand_website_only_quote(client, monkeypatch):
    with client.application.app_context():
        response = _ask(_make_vertex_handler(client, monkeypatch),
                        'Actually, we need WhatsApp too. What would the first month cost?', {
                            'conversation_history': [
                                {'role': 'user', 'content': 'I only need website chat.'},
                            ],
                        })
    assert response['reply'].startswith('Business is £199/month')
    assert '£209.36' in response['reply']


@pytest.mark.parametrize('turns', [
    (
        ('I was looking at the Business plan because I wanted WhatsApp. Which plan covers that?', 'Business (£199/month'),
        ('Actually we only need website chat. What is our first month with a £10 AI credit pack?', '£109.36 for those two items'),
        ('We now need email handling as well. How much is the first month with £25 AI credit?', '£224.59 for those two items'),
    ),
    (
        ('How much is Starter in the first month?', '£109.36 for those two items'),
        ('How much for Scale in the first month?', '£359.36 for those two items'),
        ('And with a £25 AI credit pack, what is my first-month total?', '£374.59 for those two items'),
    ),
    (
        ('How much is the Business plan in the first month?', '£209.36 for those two items'),
        ('We only need website chat. Which plan fits?', 'Starter (£99/month'),
        ('And what would the first month cost with £25 AI credit?', '£124.59 for those two items'),
    ),
    (
        ('Not Starter. How much is Scale in the first month with £25 AI credit?', '£374.59 for those two items'),
        ('What about with £50 AI credit in the first month?', '£399.97 for those two items'),
    ),
    (
        ('We only need website chat. What would the first month cost with £10 AI credit?', '£109.36 for those two items'),
        ('What would I pay in the first month for the Business plan with £10 AI credit?', '£209.36 for those two items'),
        ('And what would month one cost with £25 AI credit?', '£224.59 for those two items'),
    ),
])
def test_public_chat_quotes_the_latest_plan_or_narrowed_requirements(client, app, monkeypatch, turns):
    monkeypatch.delenv('OPENAI_API_KEY', raising=False)
    monkeypatch.setattr(subscriptions, 'internal_business', lambda tenant: tenant == 'EXAMPLE')
    monkeypatch.setattr(
        app.container, 'settings',
        replace(app.container.settings, PLATFORM_MARKETING_TENANT='EXAMPLE', BASE_URL='https://vertex-seven.com'),
    )
    token = None
    for prompt, expected in turns:
        payload = {'tenant': 'EXAMPLE', 'message': prompt}
        if token:
            payload['conversation_token'] = token
        response = client.post('/chat_api', json=payload)
        assert response.status_code == 200, response.json
        assert expected in response.json['reply'], (prompt, response.json['reply'])
        assert response.json['actions'][0]['url'] == 'https://vertex-seven.com/console/?apply=1'
        token = response.json['conversation_token']
        assert token


@pytest.mark.parametrize(('question', 'lead', 'path'), [
    ('I have £130 total this month. Does that cover Starter and a £50 AI credit pack?',
     'No — Starter plus the £50 AI credit pack costs £149', '/console/?apply=1'),
    ('Is £205 enough for Business with a £25 prepaid AI pack?',
     'No — Business plus the £25 AI credit pack costs £224.59', '/console/?apply=1'),
    ('What is my first month on Starter with no AI credit and no setup?',
     'Starter is £99 for the first month', '/console/?apply=1'),
    ('I want Starter with no paid AI replies. Is £100 total enough for month one?',
     'Yes — Starter costs £99/month', '/console/?apply=1'),
    ('What is the first month total for Business with a £15 AI top-up?',
     'There is no £15 prepaid AI credit pack', '/ai-usage-pricing'),
])
def test_first_month_quote_respects_credit_choice(client, monkeypatch, question, lead, path):
    with client.application.app_context():
        response = _ask(_make_vertex_handler(client, monkeypatch), question)
    assert response['reply'].startswith(lead)
    assert response['actions'][0]['url'] == 'https://vertex-seven.com' + path


@pytest.mark.parametrize(('question', 'message', 'path'), [
    ('Can I subscribe to Scale today?', 'after your business has been approved', '/console/?apply=1'),
    ('Can I pay for Starter today without waiting for approval?', 'no payment when you apply', '/console/?apply=1'),
    ('We need 16 staff accounts. Can I subscribe to Scale today?',
     'None of our three standard public plans covers 16 staff accounts', '/contact'),
    ('My business is already approved. How do I subscribe to Business?',
     'choose Business in Subscription', '/console/subscription?plan=business'),
])
def test_checkout_question_distinguishes_applying_from_buying(client, monkeypatch, question, message, path):
    with client.application.app_context():
        response = _ask(_make_vertex_handler(client, monkeypatch), question)
    assert message in response['reply']
    assert response['actions'][0]['url'] == 'https://vertex-seven.com' + path


def test_brief_first_month_total_includes_the_requested_credit(client, monkeypatch):
    with client.application.app_context():
        handler = _make_vertex_handler(client, monkeypatch)
        res = _ask(handler, 'I only need website chat for my plumbing business. What is the cheapest plan '
                            'and first-month total if I add £10 in AI credit? One sentence please.')
        assert 'Starter' in res['reply']
        assert '£109.36' in res['reply']
        assert '£99' in res['reply'] and '£10' in res['reply']
        assert '\n' not in res['reply'] and len(re.findall(r'\.(?!\d)', res['reply'])) == 1


def test_after_hours_repair_quote_explains_capture_and_inbox(client, monkeypatch):
    with client.application.app_context():
        handler = _make_vertex_handler(client, monkeypatch)
        res = _ask(handler, 'If a customer needs a repair quote at 10 pm, can the chat collect the details '
                            'and where do I see it the next morning?')
        assert res['reply'].startswith('Yes — once you turn on')
        assert 'Sales & Customers' in res['reply']
        assert 'nothing is booked or charged automatically' in res['reply']
        assert res['actions'][0]['url'] == 'https://vertex-seven.com/#enquiry-example'


@pytest.mark.parametrize('question', [
    'Where can I get the subscription?',
    'a place to sign up',
    "we're can I get the subscription",
    'Can I subscribe to Starter?',
])
def test_whatsapp_signup_has_a_verified_application_link(client, monkeypatch, question):
    with client.application.app_context():
        handler = _make_vertex_handler(client, monkeypatch)
        result = handler.handle(question, SimpleNamespace(tenant='VERTEX', channel='whatsapp'), {})
        result = handler.finalize_navigation(result, 'whatsapp')
        assert result['reply'].count('https://vertex-seven.com/console/?apply=1') == 1
        assert 'approv' in result['reply'].lower()


def test_whatsapp_does_not_render_unverified_action_urls(client, monkeypatch):
    with client.application.app_context():
        handler = _make_vertex_handler(client, monkeypatch)
        result = handler.finalize_navigation({
            'reply': 'Hello.',
            'actions': [{'type': 'navigate', 'label': 'Continue', 'url': 'https://unknown.example/'}],
        }, 'whatsapp')
        assert result['reply'] == 'Hello.'

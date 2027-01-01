"""Public buying questions built from the same price catalogue as checkout."""
from service.plan_catalog import public_plans
from service.public_brand_content import _plan_prices, _prepaid_processing
from service.public_site_content import Solution

# Everyday questions about Vertex Seven itself. One copy feeds the FAQ page, the
# assistant's saved facts and the replies used while paid AI is unavailable.
# Keep them in step with /terms.
EVERYDAY_FAQS = {
    'payment_methods': (
        'How do I pay?',
        "Online by card, through Stripe's secure checkout. You apply first and pay nothing until your business is approved."),
    'refunds': (
        'Can I get a refund?',
        'Cancelling stops the next renewal but does not automatically refund earlier payments. To ask for a refund or report a '
        'wrong charge, email support@vertex-seven.com with your business name and payment reference. Unused AI credit is not '
        'refunded at our discretion. Your statutory rights are not affected.'),
    'invoices': (
        'Where are my invoices and receipts?',
        'Sign in, open Subscription and go to Payment history. Receipts for AI credit are in AI Spending.'),
    'sign_up': (
        'How do I sign up?',
        'Apply on the website, verify your email, then sign in and set up an authenticator. Once your business is approved, '
        'choose a plan and start the 14-day trial with a card.'),
    'premises': (
        'Do you have an office or parking?',
        'No. Vertex Seven works online across the UK, so there is no office or shop to visit and no parking. '
        'You can reach the team at info@vertex-seven.com.'),
}

# The FAQ page already carries a longer version of this one.
SETUP_TIME = ('Allow 2 to 4 hours for a typical website, including testing. WhatsApp can take 1 to 3 weeks if the provider '
              'has to approve your number.')


def everyday_answer(question):
    """Answer one short, whole question from EVERYDAY_FAQS; anything longer or mixed goes on as normal."""
    import re

    text = ' '.join(question.casefold().replace('\u2019', "'").split()).strip(' ?.!')
    text = re.sub(r'^(?:hi|hey|hello|ok|okay)[,.!]? +|,? (?:please|thanks)$', '', text)
    patterns = {
        'payment_methods': r"(?:how (?:do|can|would) (?:i|we) pay(?: you| for (?:it|this|v7))?|(?:what|which) payment (?:methods?|types?|options?) "
                           r"(?:do you (?:take|accept|offer)|are there)|(?:do|can) you (?:take|accept) (?:cash|cards?|card payments?|credit cards?|debit cards?)"
                           r"|can (?:i|we) pay (?:by|with|in) (?:cash|card|credit card|debit card)|payment methods?)",
        'refunds': r"(?:(?:can|could|do) (?:i|we) get (?:a refund|my money back)|(?:do|can) you (?:do|offer|give) refunds?"
                   r"|how do (?:i|we) (?:get|ask for|request) a refund|(?:what(?:'s| is) your )?refunds?(?: policy)?)",
        'invoices': r"(?:where (?:is|are|can i find|do i find) (?:my|the) (?:invoices?|receipts?)(?: (?:and|or) (?:invoices?|receipts?))?"
                    r"|(?:can|how do|how can) i (?:get|download) (?:an?|my) (?:invoice|receipt)s?)",
        'premises': r"(?:(?:is there|do you have|have you got) (?:any |a |an )?(?:parking|car park|office|shop)(?: (?:i can visit|nearby|there))?"
                    r"|can (?:i|we) (?:visit|come to) (?:you|your (?:office|shop))|where(?:'s| is) your (?:office|shop)|where can (?:i|we) park)",
    }
    if re.fullmatch(r"how long (?:does|will) (?:the )?(?:set ?up|it) take(?: to set ?up)?|how long to set ?up", text):
        return SETUP_TIME
    for key, pattern in patterns.items():
        if re.fullmatch(pattern, text):
            return EVERYDAY_FAQS[key][1]
    return None


def public_faq() -> Solution:
    sections = [
        ("What is V7 Agents and who provides it?", "V7 Agents is the configurable AI sales assistant platform provided by Vertex Seven. Vertex Seven is the brand; V7 Agents is the product. Our official website is vertex-seven.com. We operate online and serve businesses across the United Kingdom without in-person customer appointments."),
        ("Which businesses can use V7 Agents?", "Retailers, online stores, service businesses and multi-branch companies can configure V7 with their own products or services, prices, FAQs, policies, opening hours, delivery areas, branches, current offers and contact paths. A service business can explain its quote process; a retailer can help visitors compare supplied products. Suitability depends on the knowledge and integrations your business configures. Accountants and accountancy firms are not eligible. Estate agents are reviewed before approval."),
        ("How much does V7 Agents cost?", _plan_prices() + ". The subscription pays for the platform and the assistance fee is separate from recurring monthly billing. Review the homepage comparison and final checkout before purchasing."),
        ("Are AI tokens included in the subscription?", _prepaid_processing() + " Customers choose their supported model. Extra processing credit can be purchased through the workspace if the included amount is used up."),
        ("Is monthly AI credit part of my subscription?", "Yes. Each paid month includes AI credit for the plan: £10 on Starter and Business, £20 on Scale. Unused included credit does not roll over and is used before purchased credit. Optional monthly scheduled AI credit packs are billed separately if you want more than the included amount. Cancelling stops future renewals at the end of the billing period. Unused included credit expires when the subscription ends; purchased credit stays. Automatic recharge is a separate setting."),
        ("Is there a free trial?", "Yes. After business approval, a 14-day trial starts with a card collected in Stripe Checkout. The trial includes £1 of free AI credit. The first subscription charge is taken when the trial ends unless you cancel. Each business can use one trial."),
        ("How many messages can my AI credit cover?", "There is no fixed message allowance. The cost depends on the selected model, input tokens, output tokens and applicable cached-token pricing. Longer context or responses can use more credit. Your authorised workspace shows available models, pricing, usage history and charges; a message count alone does not determine the bill."),
        ("What happens when prepaid credit runs out?", "Chargeable model requests pause when available credit cannot safely cover the next request. Saved business knowledge remains available. Business owners can buy another one-time top-up. There are no automatic usage overage invoices. Automatic recharge is optional and requires separate saved-card authorisation and platform availability."),
        ("Does WhatsApp include a phone number and Meta messaging fees?", "Every plan includes website chat and WhatsApp. Business adds email. Scale adds experimental phone calling. A WhatsApp number is not supplied. You need a suitable business number and a configured Meta or Twilio provider connection. Number rental, Meta or provider messaging fees and extra AI processing credit are separate costs. Website embedding does not automatically activate WhatsApp."),
        ("How long does setup take?", "For planning, allow 5 to 10 minutes for a first draft if you have a public website and a clean CSV or JSON price list ready. You review the pages and prices before applying them. Allow 2 to 4 hours for a typical website launch including testing, and 1 to 3 weeks for WhatsApp if you need provider approval. These estimates depend on your access, data and provider."),
        ("Can a person take over a WhatsApp chat?", "Yes. On Business and Scale, open Conversations, choose the website or WhatsApp chat and select Take over. The AI pauses while you reply. Select Hand back to AI to resume. Owners can grant individual staff permission in Team access. WhatsApp replies require a connected number and a customer message in the last 24 hours. Starter does not include takeover."),
        ("Can I connect my own Twilio or Resend account?", "Yes, where your plan includes the channel. An owner can connect their own Twilio account for WhatsApp or experimental phone calling, or their own Resend account for support email. The number or domain must already belong to that account, Twilio callbacks must already point at V7, and a Resend domain must already be verified for sending and receiving. V7 does not buy numbers or register WhatsApp senders. Meta WhatsApp stays operator-configured."),
        ("Can someone take over a phone call?", "On Scale, experimental phone calling can transfer a live call to a saved team number, or the owner can answer in the browser when that option is configured. Phone handover is experimental and is not included on Starter or Business."),
        ("Can I customise the website chat widget?", "Yes. The website widget section combines testing and customisation. Configure the welcome message, supported styles, colours, branding and conversation tone, then use the generated embed instructions on your approved website. Test the live widget on mobile as well as desktop before publishing."),
        ("Can V7 use knowledge from my existing website?", "Yes. Your workspace can import up to 20 public pages from the HTTPS website saved in your business profile. Relevant excerpts can supplement your catalogue, FAQs and policies. The import is not a live connection to your whole website: review the imported information and refresh it when pages change. Keep important prices, availability and business rules current in their management screens. Private account pages and shop inventory are not automatically connected."),
        ("Can the agent link to checkout or collect an enquiry?", "You can configure approved website destinations for product, checkout, booking and support pages. The agent can offer a relevant link for the visitor to open and review. Where enabled, website chat can also open a quote, callback or consultation request form. Opening a link or form does not submit an enquiry, take payment or confirm an appointment. The customer must complete the relevant website or form workflow; your team remains responsible for follow-up."),
        ("Will the assistant book appointments or take payments automatically?", "Knowledge configuration alone does not connect booking, checkout, stock or payment systems. Those actions need the relevant working integration. A consultation enquiry is not a confirmed booking. Configure a contact path your team monitors for human follow-up."),
        ("Are AI replies always accurate, and is 24/7 uptime guaranteed?", "AI replies can be incorrect. Maintain current business facts and test known, missing and out-of-scope questions. Replies depend on provider configuration, available credit and service availability; this website does not promise uninterrupted uptime or guaranteed sales results."),
        *EVERYDAY_FAQS.values(),
    ]
    plan_summary = ", ".join(
        f"{plan['name']} £{plan['monthly_pence'] // 100}/month"
        for plan in public_plans()
    )
    return {
        "title": "V7 Agents FAQs: Pricing, AI Credit & WhatsApp | Vertex Seven",
        "description": "Answers about V7 Agents pricing, included AI credit, the 14-day trial, WhatsApp fees, website embedding and customisation.",
        "label": "V7 Agents FAQs", "h1": "V7 Agents: questions before you get started",
        "intro": "Clear answers about Vertex Seven's website sales assistant, what you pay for and what your business needs to configure.",
        "quick_answer": (
            f"V7 Agents subscriptions cover the business workspace and channels ({plan_summary}). "
            "Each paid month includes AI credit, and a 14-day trial after approval includes £1 of free AI credit. "
            "There is no fixed message cap. WhatsApp numbers and Meta or Twilio messaging fees are billed separately by your provider."
        ),
        "audience": "For UK businesses comparing website chat assistants and preparing their first agent.",
        "sections": [{"heading": question, "paragraphs": [answer]} for question, answer in sections],
        "steps": [
            {"title": "Compare", "description": "Review the platform subscription, assistance fee and separate provider costs."},
            {"title": "Prepare", "description": "Collect current business knowledge and a monitored human contact path."},
            {"title": "Test", "description": "Check the chosen model, credit balance, widget and integrations before launch."},
        ],
        "caution": "These answers describe the public platform. Your workspace and checkout show the configuration and prices available to your business. Examples are not customer reviews or promised results.",
    }


def _takeover_answer(question):
    """Describe the product only. A request to speak to someone is handled separately."""
    import re

    match = re.fullmatch(
        r"(?:can|how (?:do|can)) (?:i|we|my (?:team|staff)|our (?:team|staff)|staff|an? (?:owner|person|human)) "
        r"take over (?:(?:a|an|the) )?(?:live )?(?:whats ?app (?:chat|conversation)s?|(?:a )?chat on whats ?app)"
        r"(?: on (?:the )?(starter|business|scale)(?: plan)?)?", question)
    if not match:
        return ''
    plans = [p for p in public_plans() if p['purchasable'] and p.get('staff_takeover')
             and 'whatsapp' in p['channels'] and (not match[1] or match[1] == p['id'])]
    if not plans:
        return "I can't confirm WhatsApp takeover on that plan. Please check with the team."
    names = ' and '.join(p['name'] for p in plans)
    return (f'On {names}, owners and authorised staff can open the chat in Conversations and choose Take over. '
            'The AI pauses until you hand it back or the session times out.')


def public_phone_answer(tenant, text, *, plan_context=False):
    """Only whole, public V7 questions qualify. Never infer a customer's actual bill."""
    import re
    from service import plan_catalog, subscriptions

    question = ' '.join(text.casefold().replace('’', "'").split()).rstrip('?.!')
    # Keep every match anchored. A second request must go through the normal review gates.
    question = re.sub(r'^(?:hi|hey|hello|okay|ok|yes|yeah)[,.!]? +', '', question)
    question = re.sub(r',? please$', '', question)
    brand = r'(?:v\s*(?:7|seven)|vertex (?:seven|7))(?: agents?)?'
    product = rf'(?:it|that|this|{brand}|(?:the|your) (?:subscription|service|platform))'
    intro = re.fullmatch(rf"(?:what(?:'s| is) {brand}|what (?:does {brand}|do you(?: guys)?) do)", question)
    monthly = re.fullmatch(
        rf"(?:(?:what(?:'s|s| is| are) |tell me |can you tell me )?"
        rf"(?:(?:the|your|{brand}) )?month(?:ly| lee) (?:pricing|prizing|prices?|costs?|rates?|price (?:in|ing))"
        rf"|how much(?: (?:is {product}|do you charge))? (?:per|a|each) month"
        rf"|how much (?:does {product} cost|is (?:the|your) subscription)(?: (?:monthly|(?:per|a|each) month))?"
        r"|(?:(?:what are|show me|tell me about) )?(?:(?:the|your) )?(?:monthly )?(?:subscriptions|memberships|plans)"
        r"|(?:no,? )?monthly(?: subscriptions)?"
        rf"|what (?:are your prices|does {product} cost)|(?:your )?pricing)", question)
    credit = re.fullmatch(
        r"(?:(?:does (?:that|it|the subscription) include|do you include) (?:any )?ai (?:credits?|tokens?)"
        r"|(?:is ai credit|are ai (?:credits|tokens)) included(?: in the (?:price|subscription))?)", question)
    signup = re.fullmatch(
        rf"(?:how (?:do|can) (?:i|we) (?:sign up|subscribe|apply|get started|(?:buy|purchase) {product})"
        r"|where (?:do|can) i (?:buy it|apply|subscribe|sign up)"
        r"|can i (?:sign up|apply|subscribe)(?: now)?)", question)
    from service.buyer_scope import _words
    words = _words(question)
    membership = (words & {'memberships','subscriptions','membership'} and
            not words - {'what','are','the','your','memberships','subscriptions','membership','monthly','prices'})
    capabilities = re.fullmatch(
        r"(?:which|what) channels (?:are supported|do you support|do you offer)|"
        r"(?:what(?:'s| is) included in (?:each plan|the plans)|what does each plan include)|"
        r"(?:which plans? (?:include|includes|support|supports)|do you (?:support|offer)) (whatsapp|email|phone|website chat)",
        question)
    plan_details = plan_context and re.fullmatch(r"(?:what(?:'s| is|s) included in each|what do i get with each|what do they include)", question)
    purchase = plan_context and re.fullmatch(r"where (?:do|can) i (?:get|buy) (?:it|one)", question)
    setup = re.fullmatch(r"how long (?:does|will) (?:the )?(?:(whats ?app|website(?: chat)?) )?"
                         r"(?:set ?up|onboarding) take|how long (?:does it take|will it take) to set up "
                         r"(whats ?app|website(?: chat)?|v ?7|vertex seven)", question)
    takeover = _takeover_answer(question)
    if not (intro or monthly or membership or credit or signup or capabilities or plan_details or purchase
            or setup or takeover) or not subscriptions.internal_business(tenant):
        return ''
    if takeover:
        return takeover
    if setup:
        channel = (setup[1] or setup[2] or '').replace(' ', '')
        if channel == 'whatsapp':
            return 'Allow one to three weeks if you need WhatsApp provider approval. You’ll need your own business number.'
        return ('With your website and price list ready, allow five to ten minutes for a draft. '
                'Review and testing can bring a website launch to two to four hours.')
    if capabilities or plan_details:
        requested = capabilities.group(1) if capabilities else None
        plans = [p for p in plan_catalog.public_plans() if p['purchasable']]
        if requested:
            plans = [p for p in plans if requested in p['channel_summary'].lower()]
        if not plans:
            return 'I cannot confirm an available plan for that. Please check with the team.'
        return ' '.join(f"{p['name']} includes {p['channel_summary'].replace('(experimental)', 'in testing')}."
                        for p in plans)
    if intro:
        return 'Vertex Seven makes an AI assistant that answers customer questions using your business information.'
    if credit:
        return ('Yes. Starter and Business include £10 of AI credit each paid month, and Scale includes £20. '
                'A 14-day trial includes £1 of free AI credit. Extra credit can be bought if you need more.')
    if signup or purchase:
        from service import business_applications
        if not business_applications.settings(public=True)['intake_enabled']:
            return 'Applications are currently closed. Please contact the team about availability.'
        return 'Apply on the Vertex Seven website. After approval, sign in and choose a plan under Subscription.'
    prices = []
    for plan in plan_catalog.public_plans():
        if not plan['purchasable']:
            continue
        pounds, pence = divmod(plan_catalog.price_pence(plan, 'month'), 100)
        amount = f"{pounds} pound" + ('' if pounds == 1 else 's')
        if pence:
            amount += f" and {pence} " + ('penny' if pence == 1 else 'pence')
        prices.append(f"{plan['name']} is {amount}")
    if not prices:
        return ''
    summary = prices[0] if len(prices) == 1 else ', '.join(prices[:-1]) + ' and ' + prices[-1]
    tax = ' before VAT' if plan_catalog.vat_percent() or plan_catalog.stripe_automatic_tax_enabled() else ''
    return (f'Per month, {summary}{tax}. Each paid month includes AI credit for the plan. '
            'A 14-day trial includes £1 of free AI credit.')

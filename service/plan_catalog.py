"""Server-owned V7 prices (monthly or yearly), included channels and allowances (GBP before VAT)."""

VAT_PERCENT = 20
SETUP_ASSISTANCE_PENCE = 10000
# Packs displayed for new purchases; historical checkout identifiers remain valid.
PUBLIC_AI_TOPUP_PENCE = (1000, 2500, 5000)
# Server-owned monthly scheduled AI credit packs (net GBP pence credited to wallet).
MONTHLY_AI_PACKS = {
    'gbp_10': 1000,
    'gbp_25': 2500,
    'gbp_50': 5000,
}
DEFAULT_MONTHLY_AI_PACK = 'gbp_10'
# Fixed credit added by each authorised automatic recharge.
RECHARGE_CREDIT_PENCE = 500
# Typical cost of taking a UK card payment (1.5% + 20p). AI credit prices are set to
# recover it, so every customer pays the same single price whichever card they use.
# Never add a separate card fee at checkout: UK rules ban surcharging consumer cards.
PAYMENT_COST_BPS = 150
PAYMENT_COST_FIXED_PENCE = 20
# Stripe Tax product code for Software as a Service (SaaS) - General - Electronically Supplied Services.
STRIPE_SAAS_TAX_CODE = 'txcd_10103001'


def stripe_automatic_tax_enabled():
    """Enable Stripe Automatic Tax only after Stripe Tax is configured in Stripe Dashboard."""
    import os
    return os.getenv('V7_STRIPE_AUTOMATIC_TAX', 'false').strip().lower() == 'true'


def vat_percent():
    """Charge VAT only after the operator explicitly confirms registration."""
    import os
    return VAT_PERCENT if os.getenv('V7_VAT_REGISTERED', 'false').strip().lower() == 'true' else 0


def ai_credit_price(credit_pence, percentage=None):
    """The single all-in price for an amount of AI credit; only VAT is ever added to it."""
    if type(credit_pence) is not int or credit_pence <= 0:
        raise ValueError('invalid_ai_credit_amount')
    percentage = vat_percent() if percentage is None else percentage
    price = credit_pence
    while True:
        # Stripe rounds exclusive tax to the nearest penny, half up.
        tax = (price * percentage + 50) // 100
        cost = ((price + tax) * PAYMENT_COST_BPS + 9999) // 10000 + PAYMENT_COST_FIXED_PENCE
        if price - cost >= credit_pence:
            return {'credit_pence': credit_pence, 'subtotal_pence': price, 'tax_pence': tax,
                    'total_pence': price + tax, 'currency': 'GBP', 'vat_percent': percentage}
        price += 1


def ai_recharge_price_pence():
    """What each automatic recharge charges the saved card, including any VAT."""
    return ai_credit_price(RECHARGE_CREDIT_PENCE, 0)['total_pence']


def public_ai_credit_prices():
    return [ai_credit_price(pence) for pence in PUBLIC_AI_TOPUP_PENCE]


def format_gbp(pence):
    return f'£{pence / 100:.2f}'.removesuffix('.00')


def _join_gbp(amounts):
    labels = [format_gbp(amount) for amount in amounts]
    if len(labels) == 1:
        return labels[0]
    return ', '.join(labels[:-1]) + ' or ' + labels[-1]


def public_ai_credit_offer_lines():
    """Credit received and the all-in amount paid for each public pack."""
    lines = []
    for pack in public_ai_credit_prices():
        line = f"{format_gbp(pack['credit_pence'])} of credit for {format_gbp(pack['total_pence'])}"
        if pack['tax_pence']:
            line += f" including {pack['vat_percent']}% VAT"
        lines.append(line)
    return lines


def public_ai_credit_price_explanation():
    """Why the listed AI credit price is above the credit received."""
    offers = public_ai_credit_offer_lines()
    listed = ', '.join(offers[:-1]) + ' and ' + offers[-1]
    recharge_credit = format_gbp(RECHARGE_CREDIT_PENCE)
    recharge_price = format_gbp(ai_recharge_price_pence())
    scheduled = _join_gbp(pack['credit_pence'] for pack in public_ai_credit_prices())
    return (
        f'You receive the full credit amount: {listed}. '
        f'The optional {recharge_credit} automatic recharge adds {recharge_credit} of credit for {recharge_price}. '
        'Each listed price is higher than the credit you receive because it is the complete charge for that pack, '
        'including the cost of taking the payment. Every customer pays the same price whichever card they use, '
        'and nothing extra is added at checkout. '
        f'Monthly scheduled AI credit adds {scheduled} of credit each month at those same pack prices.'
    )

PLANS = {
    'starter': {
        'id': 'starter', 'name': 'Starter', 'audience': 'Small businesses',
        'monthly_pence': 7900, 'annual_pence': 79000, 'setup_pence': SETUP_ASSISTANCE_PENCE,
        'message_usage_model': 'ai_cost', 'ai_credit_model': 'prepaid', 'usage_billing_mode': 'prepaid',
        'website_conversations': 300, 'whatsapp_messages': 500,
        'ai_budget_pence': 0, 'included_ai_credit_pence': 1000,
        'locations': 1, 'staff': 2, 'staff_accounts': 2,
        'analytics': 'Basic', 'api_access': 'Basic', 'onboarding': 'Self-service',
        'staff_takeover': False, 'channels': ('web', 'whatsapp'),
        'channel_summary': 'Website chat and WhatsApp',
        'requires_business_number': True,
        'business_number_note': 'Requires your own business phone number for WhatsApp (not included).',
    },
    'business': {
        'id': 'business', 'name': 'Business', 'audience': 'Growing businesses',
        'monthly_pence': 17900, 'annual_pence': 179000, 'setup_pence': SETUP_ASSISTANCE_PENCE,
        'message_usage_model': 'ai_cost', 'ai_credit_model': 'prepaid', 'usage_billing_mode': 'prepaid',
        'website_conversations': 1000, 'whatsapp_messages': 2000,
        'ai_budget_pence': 0, 'included_ai_credit_pence': 1000,
        'locations': 5, 'staff': 5, 'staff_accounts': 5,
        'analytics': 'Advanced', 'api_access': 'Standard', 'onboarding': 'Assisted',
        'staff_takeover': True,
        'channels': ('web', 'email', 'whatsapp'), 'channel_summary': 'Website chat, email and WhatsApp',
        'requires_business_number': True,
        'business_number_note': 'Requires your own business phone number for WhatsApp (not included).',
    },
    'scale': {
        'purchasable': True, 'id': 'scale', 'name': 'Scale', 'audience': 'Busy businesses',
        'monthly_pence': 32900, 'annual_pence': 329000, 'setup_pence': SETUP_ASSISTANCE_PENCE,
        'message_usage_model': 'ai_cost', 'ai_credit_model': 'prepaid', 'usage_billing_mode': 'prepaid',
        'website_conversations': 3000, 'whatsapp_messages': 5000,
        'ai_budget_pence': 0, 'included_ai_credit_pence': 2000,
        'locations': 15, 'staff': 15, 'staff_accounts': 15,
        'analytics': 'Advanced', 'api_access': 'Standard', 'onboarding': 'Self-service',
        'staff_takeover': True, 'channels': ('web', 'email', 'whatsapp', 'phone'),
        'channel_summary': 'Website chat, email, WhatsApp and phone (experimental)',
        'requires_business_number': True,
        'business_number_note': 'Requires your own business phone number for WhatsApp and experimental phone calling (not included).',
    },
}


def get_plan(plan_id):
    if not isinstance(plan_id, str) or plan_id not in PLANS:
        raise ValueError('invalid_subscription_plan')
    plan = PLANS[plan_id]
    return {**plan, 'purchasable': plan.get('purchasable', True), 'website_conversations_enforced': False,
            'whatsapp_messages_enforced': False, 'included_ai_credit_pence': included_ai_credit_pence(plan),
            'trial_days': TRIAL_DAYS, 'trial_ai_credit_pence': TRIAL_AI_CREDIT_PENCE}


def require_purchasable(plan):
    if not plan['purchasable']:
        raise ValueError('plan_coming_soon')


# 14-day trial after business approval. Card is collected at Checkout; the first
# charge happens when the trial ends unless the customer cancels.
TRIAL_DAYS = 14
TRIAL_AI_CREDIT_PENCE = 100
# Checkout metadata version. Older open sessions are expired and replaced.
CHECKOUT_BILLING_VERSION = 'tiered_v2'
# Previous public monthly prices, kept so existing Stripe contracts still verify.
HISTORICAL_MONTHLY_PENCE = {'starter': 9900, 'business': 19900, 'scale': 34900}

# Stripe recurring intervals. Yearly is paid up front; allowances stay monthly.
INTERVALS = ('month', 'year')
# Yearly billing is not offered: new checkouts and plan changes are monthly only.
# The yearly code stays so a subscription already billed yearly keeps renewing.
YEARLY_OFFERED = False


def interval_offered(interval):
    """Whether a business may newly choose ``interval``."""
    return interval == 'month' or (interval == 'year' and YEARLY_OFFERED)


def price_pence(plan, interval):
    """The recurring price for ``interval``; anything else is refused."""
    if interval not in INTERVALS:
        raise ValueError('invalid_billing_interval')
    return plan['monthly_pence'] if interval == 'month' else plan['annual_pence']


def accepted_price_pence(plan, interval):
    """Current catalog prices plus the previous public prices for existing contracts."""
    current = price_pence(plan, interval)
    historical = HISTORICAL_MONTHLY_PENCE.get(plan.get('id'))
    if historical is None:
        return {current}
    previous = historical if interval == 'month' else historical * 10
    return {current, previous}


def included_ai_credit_pence(plan):
    """Monthly included AI credit for a paid plan period, in pence."""
    if not isinstance(plan, dict):
        return 0
    value = plan.get('included_ai_credit_pence')
    if type(value) is int and value > 0:
        return value
    stored = PLANS.get(plan.get('id'), {})
    value = stored.get('included_ai_credit_pence', 0)
    return value if type(value) is int and value > 0 else 0


def includes_channel(plan, channel):
    """A business without a tiered plan keeps its existing channel access."""
    if not isinstance(plan, dict):
        return True
    return channel in plan.get('channels', PLANS.get(plan.get('id'), {}).get('channels', ()))


def public_included_credit_summary():
    """Public wording for included credit, trial credit and extra packs."""
    starter = format_gbp(PLANS['starter']['included_ai_credit_pence'])
    business = format_gbp(PLANS['business']['included_ai_credit_pence'])
    scale = format_gbp(PLANS['scale']['included_ai_credit_pence'])
    trial = format_gbp(TRIAL_AI_CREDIT_PENCE)
    return (
        f'Starter and Business include {starter} of AI credit each paid month; Scale includes {scale}. '
        f'Included credit is used before purchased credit and unused included credit does not roll over. '
        f'After business approval, a {TRIAL_DAYS}-day trial includes {trial} of free AI credit. '
        'A card is required to start the trial. The first subscription charge is taken when the trial ends unless you cancel. '
        'Further AI credit can be bought at the listed pack prices.'
    )


def public_plans():
    """Return all public plans with their configured channels (Scale includes experimental phone)."""
    return [get_plan(plan_id) for plan_id in PLANS]

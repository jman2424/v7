"""Live public V7 terms for the configured internal marketing agent only.

Other tenants use their own saved offers. No account, referral code or payment
record is supplied to a public conversation.
"""
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
import re
from typing import Any
from flask import current_app

from service import referrals, subscriptions
from service.plan_catalog import SETUP_ASSISTANCE_PENCE, public_plans, vat_percent
from service.website_destinations import validate


def _money(pence: int) -> str:
    return f'£{Decimal(pence) / 100:.2f}'.removesuffix('.00')


def _public_channel_summary(plans: list) -> str:
    live = [f"{plan['name']} includes {plan['channel_summary'].lower()}"
            for plan in plans if plan['purchasable']]
    return ('. '.join(live) + '. WhatsApp and experimental phone calling require your own business phone number '
            'and provider setup (Meta or Twilio); number rental and provider charges are separate.')


def setup_support() -> str:
    from service.platform_promotions import public_flags
    flags = public_flags()
    text = ('Your workspace includes the embed snippet and step-by-step guidance; your team or website developer adds and tests it. '
            f'Optional one-time assistance costs {_money(SETUP_ASSISTANCE_PENCE)} before applicable tax or an accepted discount. It covers help importing authorised business data, fixing AI answers and improving responses, and guidance for email and WhatsApp setup where included in your plan. Public website imports require your authorisation and review. '
            'A business that sets itself up does not need it. '
            'Website editing, installation by Vertex Seven, custom development and third-party integrations '
            'are not included as a done-for-you implementation service. ')
    if not flags['assistance_enabled']:
        text += ('New setup assistance checkouts are temporarily paused while we work through existing requests. '
                 'You can still subscribe and set up V7 yourself. Already-paid assistance remains supported. ')
    if flags['highstreet_enabled'] and flags['highstreet_public']:
        text += ('MHIGHSTREET gives free optional one-time assistance and 50% off the first subscription month only; '
                 'later months use the normal plan price. ')
    return text + ('Business approval and verified checkout completion are required. '
                   'Accepted discounts do not stack or cover AI credit or provider fees. '
                   'Previously accepted offers keep their saved terms.')


_PRIVATE_CODE_REPLY = ('Promotional codes are checked privately in Subscription before checkout. '
                       'I can explain standard plan prices and optional setup assistance.')


_PROMOTION = re.compile(r'\b(?:codes?|offers?|coupons?|promos?|promotions?|campaigns?|discounts?|redeem\w*|checkout|discounted|savings|free|off)\b', re.I)


@dataclass(frozen=True)
class _OfferPrivacy:
    codes: re.Pattern | None = None
    names: re.Pattern | None = None
    word_codes: re.Pattern | None = None
    unavailable: bool = False

    def matches(self, text: str, *, identifier: bool = False, source: bool = False) -> bool:
        if self.codes and self.codes.search(text):
            return True
        for pattern in (self.word_codes, self.names):
            if pattern and pattern.search(text):
                if identifier or (source and pattern is self.word_codes):
                    return True
                if pattern.fullmatch(text.strip(' .?!')) or _PROMOTION.search(text):
                    return True
                subject = re.sub(r'^(?:what is|what about|tell me about)\s+', '', text, flags=re.I)
                if pattern.fullmatch(subject.strip(' .?!')):
                    return True
        return False


def _offer_privacy(tenant):
    from flask import has_app_context, has_request_context, request
    if not tenant:
        return _OfferPrivacy()
    cache = request.environ.setdefault('v7.offer_privacy', {}) if has_request_context() else {}
    if tenant in cache:
        return cache[tenant]
    codes, names, word_codes = [], [], []
    if subscriptions.internal_business(tenant):
        from service.platform_promotions import public_flags
        flags = public_flags()
        # SETUP is also an ordinary word in questions about installation.
        codes.append(r'\b(?:code\s+setup|setup\s+(?:offer|code)|use\s+setup\s+for|setup\s+was\s+free)\b')
        codes.append(r'(?-i:\bSETUP\b)(?!\s+(?:assistance|support|help|fees?|costs?|guidance|instructions)\b)')
        if not flags['highstreet_enabled'] or not flags['highstreet_public']:
            codes.append(r'\b(?:m[\s_-]*high[\s_-]*street|muslim[\s_-]*high[\s_-]*street)\b')
        if not flags['referrals_public']:
            codes.append(r'\breferr?als?\b')
    unavailable = False
    if has_app_context():
        try:
            rows = current_app.container.storage.read_json(tenant, 'offers.json')
            if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
                raise ValueError('invalid_offer_document')
        except FileNotFoundError:
            rows = []
        except (OSError, ValueError):
            rows = []
            unavailable = True
        for row in rows:
            if row.get('agent_visible') is False:
                for key in ('code', 'title'):
                    value = row.get(key)
                    if isinstance(value, str) and value.strip():
                        value = value.strip()
                        # Codes are identifiers even when they contain only letters.
                        # Titles often overlap ordinary vocabulary such as Delivery.
                        parts = names
                        if key == 'code':
                            parts = word_codes if value.isalpha() else codes
                        parts.append(r'(?<!\w)' + re.escape(value) + r'(?!\w)')
    policy = _OfferPrivacy(re.compile('|'.join(codes), re.I) if codes else None,
                           re.compile('|'.join(names), re.I) if names else None,
                           re.compile('|'.join(word_codes), re.I) if word_codes else None, unavailable)
    cache[tenant] = policy
    return policy


def offer_policy_unavailable(tenant):
    return _offer_privacy(tenant).unavailable


def private_code_answer(question, tenant):
    """Withhold private promotions without intercepting ordinary service questions."""
    if not _offer_privacy(tenant).matches(question):
        return None
    if subscriptions.internal_business(tenant):
        return _PRIVATE_CODE_REPLY
    return 'Please check promotional codes privately with the business. I can help with standard prices and public offers.'


def automatic_setup_answer(question: str, tenant: str, *, all_offers: bool = False) -> str | None:
    """Only public, active promotions can be described to customers."""
    if not tenant or not subscriptions.internal_business(tenant):
        return None
    private = private_code_answer(question, tenant)
    if private:
        return private
    from service.platform_promotions import public_flags
    flags = public_flags()
    if re.search(r'\bMHIGHSTREET\b', question, re.I) and flags['highstreet_public'] and flags['highstreet_enabled']:
        return setup_support()
    assistance = re.search(r'\b(?:assistance|assitance|assitence|assistence|setup\s+(?:help|fee|cost)|set\s*up\s+help)\b', question, re.I)
    if assistance and re.search(r'\b(?:cost\w*|pric\w*|fees?|how much|what|include\w*|help)\b', question, re.I):
        return setup_support()
    if not all_offers:
        return None
    rows = []
    if flags['highstreet_enabled'] and flags['highstreet_public']:
        rows.append(setup_support())
    if flags['referrals_public'] and referrals.public_offer(tenant)['enabled']:
        rows.append('A referral offer is available. Ask for its current eligibility and reward terms.')
    return '\n\n'.join(rows) or 'No public promotional offers are currently advertised. Check any code privately in Subscription before checkout.'



def public_setup_policy(tenant):
    if not tenant or not subscriptions.internal_business(tenant):
        return None
    return {'question': 'What do setup guidance, optional assistance and assistance codes include?',
            'answer': setup_support(), 'answer_complete': True,
            'authority': 'Current platform service scope and billing offers override older imported implementation claims.'}


def public_knowledge(tenant):
    if not tenant or not subscriptions.internal_business(tenant):
        return None
    from service.platform_promotions import public_flags
    if not public_flags()['referrals_public']:
        return None
    offer = referrals.public_offer(tenant)
    plans = []
    for plan in public_plans():
        if not plan['purchasable']:
            continue
        regular = plan['monthly_pence']
        first = int((Decimal(regular) * (100-offer['percent']) / 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
        setup = int((Decimal(plan['setup_pence']) * (100-offer['joining_setup_percent']) / 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
        plans.append({'name':plan['name'], 'standard_monthly':f'£{regular/100:.2f}',
                      'referred_first_month':f'£{first/100:.2f}', 'referred_setup':f'£{setup/100:.2f}'})
    return {**offer, 'authority':'Current platform billing rules; override older imported referral descriptions.',
            'scope':'V7 platform referral programme, not a discount on other businesses products.',
            'eligibility':'New business accepts a valid referral code before its first checkout.',
            'joining_business':'First subscription month discounted; the accepted joining assistance percentage applies only to unpaid assistance.',
            'referrer':'Reward earned only after verified first subscription payment. Applies to its next subscription month and any unpaid assistance.',
            'pause_rule':'Disabling stops new claims. Previously accepted offers and earned rewards retain their saved terms.',
            'payment_action':'Sign in and explicitly accept the referral in Account & security or Subscription before checkout. Chat cannot grant discounts or take payment.',
            'prices':plans}


def public_destinations(tenant, configured):
    if not tenant or not subscriptions.internal_business(tenant):
        return []
    origin = current_app.container.settings.BASE_URL.rstrip('/')
    candidates = [
        {'id':'platform_referrals','label':'Referral settings','url':origin+'/console/account#business-referrals',
         'purpose':'Sign in to share or accept a referral before checkout; this does not apply a discount by itself.'},
        {'id':'platform_plans','label':'Compare subscription plans','url':origin+'/#pricing',
         'purpose':'Compare current platform subscription plans and assistance fees.'},
    ]
    from service.platform_promotions import public_flags
    if not public_flags()['referrals_public']:
        candidates = [row for row in candidates if row['id'] != 'platform_referrals']
    for plan in public_plans():
        if not plan['purchasable']:
            continue
        candidates.append({'id':'platform_plan_'+plan['id'], 'label':'Choose '+plan['name'],
                           'url':origin+'/console/subscription?plan='+plan['id'],
                           'purpose':'Sign in to select this subscription plan and review checkout; no payment occurs by opening it.'})
    # Explicit owner configuration, including disabled destinations, wins.
    configured_urls = {row['url'] for row in configured}
    configured_ids = {row['id'] for row in configured}
    try:
        return [row for row in validate(candidates) if row['url'] not in configured_urls and row['id'] not in configured_ids]
    except ValueError:
        return []  # Non-public development origins have no customer links.


def public_plan_context(tenant):
    """Current, allowlisted entitlements; legacy unenforced counters are omitted."""
    if not tenant or not subscriptions.internal_business(tenant):
        return None
    from service.ai_budget import customer_pack_options
    plans = public_plans()
    return {
        'authority': 'Current platform billing catalogue; use these terms over any older FAQ, imported page, or conversation history.',
        'plans': [{'id': plan['id'], 'name': plan['name'],
                   'channels': plan['channel_summary'], 'purchasable': plan['purchasable'],
                   'monthly_pence': plan['monthly_pence'], 'setup_pence': plan['setup_pence'],
                   **{key: plan[key] for key in ('locations', 'staff_accounts', 'analytics', 'onboarding')}}
                  for plan in plans],
        'channel_availability': _public_channel_summary(plans),
        'credit_pack_values': [_money(pack['credit_pence']) for pack in customer_pack_options()],
        'usage': 'AI processing credit is separately prepaid; none is included. There is no fixed message allowance. Usage depends on the selected model and tokens.',
        'whatsapp': 'WhatsApp and email are included from Business; experimental phone calling is included in Scale. WhatsApp and phone require your own business phone number and provider setup (number rental and Meta/Twilio charges are separate).',
        'implementation_support': setup_support(),
        'vat_percent': vat_percent(),
    }


def automatic_offer_answer(question, knowledge):
    """Exact live policy remains available if paid AI is unavailable."""
    import re
    if not knowledge or not re.search(r'\b(?:referr?al|refer|referrals|invitar|recomendar|parrainage|parrainer)\b|إحالة|الإحالات',question,re.I):
        return None
    if not knowledge['enabled']:
        return 'New referrals are paused. Previously accepted offers and earned rewards keep their saved terms. Sign in to Account & security to view your referral.'
    setup = 'no assistance fee (£0)' if knowledge['joining_setup_percent']==100 else f"{knowledge['joining_setup_percent']}% off unpaid assistance"
    return (f"A new referred business receives {knowledge['percent']}% off its first subscription month and {setup}. "
            'It must accept a valid referral code before its first checkout. '
            f"The referrer earns {knowledge['percent']}% off its next subscription month and {knowledge['sponsor_setup_percent']}% off any unpaid assistance after the first subscription payment is verified. "
            'AI credit is separate. Existing assistance payments are not refunded and discounts do not stack. '
            'Sign in to Account & security or Subscription to share or accept a referral.')


def automatic_buyer_answer(question: str, knowledge: dict | None, history=None) -> str | None:
    """Use public tariff facts, not saved FAQ text or an estimated model quote."""
    if not knowledge or re.search(r'\b(?:cancel\w*|refund\w*|referr?al|refer|discount\w*|coupon\w*|promo(?:tion)?\w*|codes?)\b',
                                  question, re.I):
        return None
    channel = bool(re.search(r'\b(?:whats\s*app|channels?|phone (?:handling|calls?|receptionist|support)|'
                             r'(?:ai|voice) receptionist|call handling)\b', question, re.I)
                   or (re.search(r'\b(?:include\w*|included with)\b', question, re.I)
                       and re.search(r'\b(?:starter|business plan|scale|plans?)\b', question, re.I)))
    if channel and re.search(r'\b(?:connect|configure|integrate|link|error|webhook|troubleshoot|broken|'
                             r'how (?:do|can) i (?:set up|add))\b', question, re.I):
        channel = False
    credit = bool(re.search(r'\b(?:ai (?:usage |processing )?(?:credit|spending|budget)|'
                            r'(?:prepaid|processing|usage) credit|credit (?:pack|top.?up)|top.?ups?|is ai included)\w*\b',
                            question, re.I))
    first = bool(re.search(r'\b(?:first month|upfront|up front|to get started|initial (?:payment|cost)|'
                           r'startup cost)\b', question, re.I)
                 and (credit or re.search(r'\b(?:first month|cost|total|pay|charge\w*|price|how much|payment)\b',
                                          question, re.I)))
    setup = bool(re.search(r'\b(?:setup assistance|setup help|guided setup|(?:do you|does v7|will you) '
                           r'(?:install|set up))\b', question, re.I))
    if not any((channel, credit, first, setup)):
        return None
    if setup and not any((channel, credit, first)):
        return knowledge['implementation_support']
    from service.ai_budget import customer_pack_options
    plans = public_plans()
    packs = customer_pack_options()
    prior = ' '.join(row['content'] for row in (history or [])[-4:] if isinstance(row, dict)
                     and row.get('role') == 'user' and isinstance(row.get('content'), str))
    def named_plan(text):
        return next((plan for plan in plans if re.search(r'\b'+re.escape(plan['name'])+r'\b',
                                                       text, re.I)), None)
    # "I run a small business" describes the buyer, not a request for Business.
    def explicit_plan(text):
        if re.search(r'\bstarter\b', text, re.I):
            return named_plan('Starter')
        for name in ('Business', 'Scale'):
            label = re.escape(name)
            if (re.fullmatch(r'\s*'+label+r'\s*[?.!]?\s*', text, re.I)
                    or re.search(r'\b'+label+r'\s+(?:plan|tier|package)\b', text, re.I)
                    or re.search(r'\b(?:for|on|with|about|choose|buy|select)\s+'+label+r'(?=\s*(?:[?.!,]|$)|\s+(?:in|per|monthly)\b)', text, re.I)):
                return named_plan(name)
        return None

    plan = explicit_plan(question) or explicit_plan(prior) or plans[0]
    lines = []
    if first:
        if not plan['purchasable']:
            lines.append(f"{plan['name']} is not open for new subscriptions, so there isn’t a current first-month price to pay.")
        else:
            requested = re.findall(r'(?:£|\bGBP\s*)(\d+(?:\.\d{1,2})?)(?![\d.])', question, re.I)
            valid = {Decimal(pack['credit_pence']) / 100: pack for pack in packs}
            picked = next((valid[Decimal(value)] for value in requested if Decimal(value) in valid), packs[0])
            monthly, credit_pence = plan['monthly_pence'], picked['credit_pence']
            lines.append(f"{plan['name']} is {_money(monthly)}/month before applicable tax. "
                         f"If you choose a {_money(credit_pence)} prepaid AI-credit pack, that makes "
                         f"{_money(monthly + credit_pence)} for those two items before any applicable tax "
                         "and without optional setup assistance. This is an example, not a checkout quote.")
    if channel:
        lines.append(knowledge['channel_availability'])
    if credit or first:
        lines.append('No AI credit is included with a subscription. The separate prepaid packs in AI Budget are '
                     + ', '.join(_money(pack['credit_pence']) for pack in packs[:-1]) + ' and '
                     + _money(packs[-1]['credit_pence'])
                     + ' before applicable tax. How long the credit lasts depends on model and token usage.')
    if first or setup:
        lines.append(f"Optional one-time guided setup costs {_money(plan['setup_pence'])} before applicable tax "
                     "or an accepted discount; it isn’t required and doesn’t include installation. "
                     "Your team or web developer installs the widget.")
        from service.platform_promotions import public_flags
        if not public_flags()['assistance_enabled']:
            lines.append('New guided setup purchases are currently paused.')
        elif first and setup and plan['purchasable']:
            lines.append(f'If you also choose guided setup, those three items come to '
                         f'{_money(monthly + credit_pence + plan["setup_pence"])} before any applicable '
                         'tax or an accepted discount.')
    return '\n\n'.join(lines)


def automatic_plan_answer(question, knowledge, history=None):
    """Render actual billing plans for narrow marketing-plan questions only."""
    if not knowledge or re.search(r'\b(cancel|refund|referr?al|refer)\b', question, re.I):
        return None
    # A factual tariff shortcut cannot qualify a customer or recommend a plan.
    # Let the existing single grounded model call use actual needs and limits.
    if re.search(r'\b(?:recommend\w*|suggest\w*|should|suit\w*|best|right for|'
                 r'help me (?:choose|pick|decide)|recomiend\w*|recommand\w*)\b|أنسب|تنصح', question, re.I):
        return None
    plans = public_plans()
    names = '|'.join(re.escape(plan['name']) for plan in plans)
    plan_context = rf'\b(?:{names}|plans?|pricing)\b'
    details = r'\b(?:compar\w*|pric\w*|cost\w*|monthly|fees?|how much|staff|locations?|limits?)\b'
    explicit = bool(re.search(plan_context, question, re.I) and re.search(details, question, re.I))
    explicit = explicit or bool(re.fullmatch(r'\s*(?:show (?:me )?(?:your )?)?(?:plans|pricing)\s*[?.!]?\s*', question, re.I))
    prior = [row['content'] for row in (history or []) if isinstance(row, dict)
             and row.get('role') == 'user' and isinstance(row.get('content'), str)]
    follow_up = (bool(re.search(r'\b(?:which (?:one|plan)|how many (?:staff|locations?))\b', question, re.I))
                 and bool(re.search(r'\b(?:staff|locations?|limits?)\b', question, re.I))
                 and any(re.search(plan_context, text, re.I) and re.search(details, text, re.I)
                         for text in prior[-4:]))
    if not explicit and not follow_up:
        return None
    named = [plan for plan in plans if re.search(r'\b'+re.escape(plan['name'])+r'\b', question, re.I)]
    selected = named or plans
    lines = [f"{plan['name']}: £{plan['monthly_pence']/100:.2f}/month, billed monthly, "
             f"plus £{plan['setup_pence']/100:.2f} optional one-time assistance; "
             f"{plan['channel_summary']}; {plan['locations']} location(s), {plan['staff_accounts']} staff accounts."
             + (' Coming soon.' if not plan['purchasable'] else '')
             for plan in selected]
    from service.plan_catalog import vat_percent
    tax = f' VAT is charged at {vat_percent()}%.' if vat_percent() else ''
    if not tax and re.search(r'\b(?:vat|tax|taxes)\b', question, re.I):
        tax = ' No VAT is added to the published prices.'
    lines.append('Subscription and assistance fees are separate from prepaid AI processing credit. No AI credit is included and there is no fixed message allowance. '
                 'Usage depends on the selected model and tokens. Paid AI pauses when credit cannot cover the next request; there are no automatic overage charges. Optional £5 automatic recharge requires explicit authorisation, a monthly purchase cap and platform availability.' + tax)
    from service.platform_promotions import public_flags
    if not public_flags()['assistance_enabled']:
        lines.append('New setup assistance checkouts are temporarily paused. You can still subscribe and set up V7 yourself.')
    lines.append('One-time assistance is an optional add-on and is not needed to activate; your team or website developer installs the widget.')
    return '\n\n'.join(lines)


def current_promotion_reply(tenant: str, text: str) -> str:
    """Withhold private/retired codes from stale FAQs, history and model output."""
    if isinstance(text, str):
        private = private_code_answer(text, tenant)
        if private:
            return private
    return text


def current_promotion_knowledge(tenant: str, knowledge: dict[str, Any]) -> dict[str, Any]:
    """Withhold private promotions from every public knowledge source."""
    policy = _offer_privacy(tenant)
    if not policy.codes and not policy.names and not policy.word_codes:
        return knowledge

    def contains_private(value):
        if isinstance(value, dict):
            for key, child in value.items():
                if policy.matches(key) or contains_private(child):
                    return True
                if key in {'title', 'code'} and isinstance(child, str) and policy.matches(child, identifier=True):
                    return True
            return False
        if isinstance(value, list):
            return any(contains_private(child) for child in value)
        return isinstance(value, str) and policy.matches(value, source=True)

    def filter_fields(fields):
        result = {}
        for key, value in fields.items():
            if policy.matches(key):
                continue
            if isinstance(value, list):
                result[key] = [row for row in value if not contains_private(row)]
            elif isinstance(value, dict):
                if key in {'business', 'facts', 'agent', 'business_core', 'playbook', 'offers'}:
                    clean = filter_fields(value)
                    if clean or not value:
                        result[key] = clean
                elif not contains_private(value):
                    result[key] = value
            elif not contains_private(value):
                result[key] = value
        return result

    return filter_fields(knowledge)


def current_promotion_history(tenant, history):
    """Keep conversation turns and action records atomic."""
    if not isinstance(history, list):
        return []
    return current_promotion_knowledge(tenant, {'history': history})['history']

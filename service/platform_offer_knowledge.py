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


def _pack_prices(packs: list[dict[str, Any]], joiner: str = 'and') -> str:
    offers = [f"{_money(pack['credit_pence'])} of credit for {_money(pack.get('total_pence', pack['subtotal_pence']))}" for pack in packs]
    return ', '.join(offers[:-1]) + f' {joiner} ' + offers[-1]


def _public_channel_summary(plans: list) -> str:
    live = [f"{plan['name']} includes {plan['channel_summary'].lower()}"
            for plan in plans if plan['purchasable']]
    return ('. '.join(live) + '. WhatsApp and experimental phone calling require your own business phone number '
            'and provider setup (Meta or Twilio); number rental and provider charges are separate.')


def setup_support() -> str:
    from service.platform_promotions import public_flags
    flags = public_flags()
    text = ('Your workspace includes the embed snippet and owner install guides for WordPress, Shopify, Wix and Squarespace. Many owners can paste and test the snippet themselves. '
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
            'scope':"V7 platform referral programme, not a discount on other businesses' products.",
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
        {'id':'platform_apply','label':'Apply for V7','url':origin+'/console/?apply=1',
         'purpose':'Submit your business details for approval; no payment is taken when applying.'},
        {'id':'platform_subscription','label':'Manage subscription','url':origin+'/console/subscription',
         'purpose':'Sign in to manage a subscription. Opening the page does not change a plan.'},
        {'id':'platform_contact','label':'Contact Vertex Seven','url':origin+'/contact',
         'purpose':'Send an enquiry to the Vertex Seven team or reach us by email.'},
        {'id':'platform_quote_example','label':'See quote walkthrough','url':origin+'/#enquiry-example',
         'purpose':'View the illustrated 3-step homepage walkthrough showing how website chat collects a quote request.'},
        {'id':'platform_credit_terms','label':'AI usage & credit terms','url':origin+'/ai-usage-pricing',
         'purpose':'Review prepaid AI credit packs, usage rates, spending controls and unused credit terms.'},
        {'id':'platform_demo','label':'Try the live demo','url':origin+'/#demo',
         'purpose':'Try the free interactive Vertex Seven assistant on the homepage.'},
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
    from service.public_faq_content import EVERYDAY_FAQS
    from service.usage_policy import platform_policy
    plans = public_plans()
    return {
        "usage_policy": platform_policy(),
        'authority': 'Current platform billing catalogue; use these terms over any older FAQ, imported page, or conversation history.',
        'plans': [{'id': plan['id'], 'name': plan['name'],
                   'channels': plan['channel_summary'], 'purchasable': plan['purchasable'],
                   'monthly_pence': plan['monthly_pence'], 'setup_pence': plan['setup_pence'],
                   **{key: plan[key] for key in ('locations', 'staff_accounts', 'staff_takeover', 'analytics', 'onboarding')}}
                  for plan in plans],
        'channel_availability': _public_channel_summary(plans),
        'credit_pack_values': [_money(pack['credit_pence']) for pack in customer_pack_options()],
        'credit_pack_prices': _pack_prices(customer_pack_options()) + ' before applicable tax. These are the full prices. Each listed price is higher than the credit received because it is the complete charge for that pack, including the cost of taking the payment. Every customer pays the same price whichever card they use, and nothing extra is added at checkout.',
        'usage': 'Each paid month includes AI credit: £10 on Starter and Business, £20 on Scale. Unused included credit does not roll over and is used before purchased credit. A 14-day trial includes £1 of free AI credit. Extra credit can be bought as one-off packs of £10, £25 or £50, or as a monthly scheduled pack, in AI Budget. There is no fixed message allowance. Usage depends on the selected model and tokens.',
        'whatsapp': 'Every plan includes website chat and WhatsApp. Business adds email. Scale adds experimental phone calling. WhatsApp and phone require your own business phone number and provider setup (number rental and Meta/Twilio charges are separate).',
        'plan_fit': 'Starter fits small businesses with website chat and WhatsApp, one location and up to two staff accounts plus the owner. Business adds email, staff takeover of web and WhatsApp chats, plus more locations and staff. Scale adds experimental phone calling and higher limits.',
        'application_vs_payment': 'Only plans marked purchasable are available. Applying submits your business details for approval with no payment taken; after approval you choose a plan and pay in Subscription.',
        'handoff_capability': 'On Business and Scale, the owner and staff they choose can take over a website or WhatsApp chat from the V7 console, reply in that same chat and hand it back to the AI. The AI stays silent meanwhile and returns after 30 minutes without a staff reply. WhatsApp only allows replies within 24 hours of the customer\'s last message. Starter does not include takeover. On every plan V7 can share team contact details or capture a quote or callback request.',
        'quote_capture': 'Once quote requests are enabled in your workspace, website chat checks saved services and coverage areas, collects the customer name, contact details and job details in the built-in quote form, and saves the request to Sales & Customers for team follow-up. Nothing is booked or charged automatically.',
        'keeping_number': 'Businesses keep and bring their own business phone number (or rent one from a provider) for WhatsApp via Meta or Twilio, and for experimental phone calling on Scale via call forwarding or Twilio/Meta; number rental and provider charges are separate.',
        'no_credit_behavior': 'When prepaid AI credit cannot cover the next paid reply, paid AI pauses automatically with no automatic overage charges; saved business knowledge stays available and the workspace administrator is alerted.',
        'spending_control': 'Leave automatic recharge off (it is off by default), set up a monthly scheduled AI credit pack (£10, £25 or £50 of credit each month) or buy one-off top-ups, pick a lower-cost model in AI Budget and keep instructions concise. Paid AI stops when balance runs out with no automatic overage.',
        'website_updates': 'A public website import does not update automatically when your site changes; trigger a manual refresh in your workspace or update prices directly in Catalogue / Services. Scheduled automatic sync is only for supported store or feed connections under Data Sources & Sync.',
        'fixing_answers': 'Fix a wrong price or answer yourself in your workspace: update the saved price in Catalogue / Services, remove or update older conflicting text in FAQs or imported pages, and retest in Test your assistant.',
        'cancellation_and_unused_credit': 'Cancel renewal anytime in Subscription via Stripe controls; your plan and chat widget keep working until the end of the current paid billing period unless suspended earlier for a policy breach or disputed charge. Unused included AI credit does not roll over and expires when the paid period or subscription ends. Unused purchased AI credit carries forward while active, is non-transferable and is not refunded at discretion on cancellation (statutory rights and billing-error corrections remain unaffected).',
        'free_demo': 'After business approval, a 14-day trial includes £1 of free AI credit. A card is required to start the trial, and the first subscription charge is taken when the trial ends unless you cancel. Visitors can also try the live V7 assistant on the homepage for free. Applying takes no payment until approved.',
        'implementation_support': setup_support(),
        'everyday_questions': {key: answer for key, (_, answer) in EVERYDAY_FAQS.items()},
        'vat_percent': vat_percent(),
    }


_BRIEF_REQUEST = re.compile(
    r'\b(?:in (?:one|a single|1) sentence|one sentence|single sentence|1 sentence|'
    r'briefly|short answer|keep it (?:short|brief)|(?:just\s+)?yes\s+or\s+no|one[- ]liner|tl;?dr)\b',
    re.I,
)


def _wants_brief(question: str) -> bool:
    return bool(_BRIEF_REQUEST.search(question))


def _first_sentence(text: str) -> str:
    """Return the first complete sentence without splitting on decimals like £99.00."""
    first_para = text.strip().split('\n\n', 1)[0].strip()
    match = re.search(r'[.!?](?:\s|$)', first_para)
    if not match:
        return first_para
    return first_para[:match.start() + 1].strip()


_NUMBER_WORDS: dict[str, int] = {
    'one': 1, 'a': 1, 'single': 1, 'two': 2, 'couple': 2, 'three': 3, 'four': 4, 'five': 5,
    'six': 6, 'seven': 7, 'eight': 8, 'nine': 9, 'ten': 10, 'eleven': 11, 'twelve': 12,
    'dozen': 12, 'thirteen': 13, 'fourteen': 14, 'fifteen': 15, 'sixteen': 16, 'seventeen': 17,
    'eighteen': 18, 'nineteen': 19, 'twenty': 20, 'twenty-five': 25, 'thirty': 30, 'forty': 40,
    'fifty': 50, 'hundred': 100,
}
_WORD_ALT = '|'.join(sorted(_NUMBER_WORDS, key=len, reverse=True))
_STAFF_NOUNS = (
    r'staff(?:\s+(?:members?|accounts?))?|employees?|people|person|team\s+members?|users?|'
    r'advisors?|receptionists?|plumbers?|engineers?|technicians?|office\s+staff|agents?|workers?|others?'
)
_LOC_NOUNS = r'locations?|branches?|sites?|offices?|shops?|stores?|depots?'


def _parse_num(token: str) -> int:
    low = token.strip().lower()
    if low.isdigit():
        return int(low)
    return _NUMBER_WORDS.get(low, 0)


def _extract_staff_count(text: str) -> int:
    """Extract team/staff headcount from digits, number words, group phrases, or additive breakdowns."""
    if not text:
        return 0
    # "me and 7 others" / "myself plus seven engineers"
    me_plus = re.findall(
        rf'\b(?:me|myself|owner)\s+(?:and|plus|\+)\s+(\d+|{_WORD_ALT})\s+(?:{_STAFF_NOUNS})\b',
        text,
        re.I,
    )
    if me_plus:
        return 1 + max(_parse_num(tok) for tok in me_plus)

    # Additive role splits: "6 plumbers and 2 office staff", "six engineers plus two receptionists"
    additive = re.findall(
        rf'\b(\d+|{_WORD_ALT})\s+(?:{_STAFF_NOUNS})\s+(?:and|plus|\+)\s+(\d+|{_WORD_ALT})\s+(?:{_STAFF_NOUNS})\b',
        text,
        re.I,
    )
    if additive:
        return max(_parse_num(a) + _parse_num(b) for a, b in additive)

    found = [0]
    direct = re.compile(
        rf'\b(\d+|{_WORD_ALT})(?:[- ]+(?:person|member|strong))?\s+'
        rf'(?:of\s+(?:our|my|the)\s+)?'
        rf'(?:other\s+|active\s+|additional\s+|extra\s+|full[- ]?time\s+|part[- ]?time\s+)?(?:{_STAFF_NOUNS})\b',
        re.I,
    )
    for raw in direct.findall(text):
        found.append(_parse_num(raw))

    group = re.compile(
        rf'\b(?:team\s+of\s+(\d+|{_WORD_ALT})|'
        rf'(\d+|{_WORD_ALT})\s+of\s+us|'
        rf'(?:we\s+are|we[\'’]re|there\s+are|there[\'’]s)\s+(\d+|{_WORD_ALT})(?:\s+(?:of\s+us|staff|people|employees?))?|'
        rf'(\d+|{_WORD_ALT})[- ]+(?:person|staff|employee|man)\b)',
        re.I,
    )
    for groups in group.findall(text):
        for raw in groups:
            if raw:
                found.append(_parse_num(raw))

    if max(found) == 0 and re.search(r'\b(?:just\s+me|only\s+me|sole\s+trader|solo\s+(?:plumber|tradesperson|owner|operator)|one[- ]man\s+band)\b', text, re.I):
        return 1
    if max(found) == 0 and re.search(r'\b(?:couple\s+of\s+us|two\s+of\s+us)\b', text, re.I):
        return 2
    return max(found)


def _extract_location_count(text: str) -> int:
    if not text:
        return 0
    found = [0]
    pattern = re.compile(rf'\b(\d+|{_WORD_ALT})\s+(?:different\s+|separate\s+|active\s+)?(?:{_LOC_NOUNS})\b', re.I)
    for raw in pattern.findall(text):
        found.append(_parse_num(raw))
    return max(found)


_GBP_AMOUNT = r'(?:£\s*|\bGBP\s*)(\d+(?:\.\d{1,2})?)(?!\d|\.\d)'


def _extract_gbp_pence(text: str) -> list[int]:
    return [int(Decimal(raw) * 100) for raw in re.findall(_GBP_AMOUNT, text, re.I)]


def _extract_total_budget_pence(text: str) -> int | None:
    # Separate the overall limit from other amounts such as “£10 top-up on a £100 budget”.
    budget_match = re.search(
        r'\b(?:budget|(?:at\s+)?most|maximum|limit|can\s+only\s+spend)\s+(?:is\s+|of\s+|at\s+|only\s+)?'
        + _GBP_AMOUNT + r'|' + _GBP_AMOUNT
        + r'\s+(?:is\s+(?:my|our)\s+)?(?:first[- ]month\s+)?(?:budget|limit|cap|total|all[- ]in)\b',
        text, re.I,
    )
    if budget_match:
        return int(Decimal(budget_match.group(1) or budget_match.group(2)) * 100)
    return None


@dataclass
class _BuyerProfile:
    staff_count: int = 0
    location_count: int = 0
    wants_phone: bool = False
    wants_whatsapp: bool = False
    wants_email: bool = False
    credit_budget_pence: int | None = None
    total_budget_pence: int | None = None
    existing_customer: bool = False


_WEBSITE_ONLY = re.compile(
    r'\b(?:(?:only\s+(?:want|need)|just|only)\s+website\s+(?:chat|enquir\w*)'
    r'(?!\s*,?\s*(?:and|or|plus|alongside|with|&)\s+(?:email|whats\s*app|phone|voice)\b)|'
    r'website[- ]only|website\s+(?:chat|enquir\w*)\s+only)\b',
    re.I,
)


def _recent_buyer_questions(history, *, full_session=False) -> list[str]:
    rows = history or []
    return [
        row['content'] for row in (rows if full_session else rows[-6:])
        if isinstance(row, dict) and row.get('role') == 'user' and isinstance(row.get('content'), str)
    ]


def _extract_buyer_profile(question: str, history=None, *, full_session=False) -> _BuyerProfile:
    """Build an up-to-date buyer constraint profile across turns (latest correction wins)."""
    turns = [*_recent_buyer_questions(history, full_session=full_session), question]
    profile = _BuyerProfile()
    for turn in turns:
        staff = _extract_staff_count(turn)
        if staff > 0:
            profile.staff_count = staff
        locs = _extract_location_count(turn)
        if locs > 0:
            profile.location_count = locs

        no_phone = bool(re.search(r'\b(?:no|don[\'’]?t\s+need|without|not\s+need\w*)\s+(?:phone|calls?|voice)\b', turn, re.I))
        no_wa = bool(re.search(r'\b(?:no|don[\'’]?t\s+need|without|not(?:\s+need\w*)?)\s+whats\s*app\b', turn, re.I))
        no_email = bool(re.search(r'\b(?:no|don[\'’]?t\s+need|without|not\s+need\w*)\s+email\b', turn, re.I))
        if re.search(r'\b(?:phone\s+(?:call\w*|answer\w*|handl\w*|receptionist)|voice\s+call\w*|inbound\s+call\w*|answer\s+(?:the\s+)?phone)\b', turn, re.I):
            profile.wants_phone = not no_phone
        elif no_phone:
            profile.wants_phone = False
        if re.search(r'\bwhats\s*app\b', turn, re.I) and not re.search(r'\b(?:does\s+starter\s+come\s+with|included\s+with)\b', turn, re.I):
            profile.wants_whatsapp = not no_wa
        elif no_wa:
            profile.wants_whatsapp = False
        if re.search(r'\b(?:email\s+(?:channel|repl\w*|support|enquir\w*|handling|automation)|'
                     r'(?:need|want|require)\s+email(?=\s*(?:$|[,.!?]|\b(?:and|plus|too|alongside|as\s+well)\b)))',
                     turn, re.I):
            profile.wants_email = not no_email
        elif no_email:
            profile.wants_email = False
        # The scope of the quote is explicit; mentioning other channels in a
        # separate question this turn does not add them to the requested plan.
        if _WEBSITE_ONLY.search(turn):
            profile.wants_phone = False
            profile.wants_whatsapp = False
            profile.wants_email = False

        amounts = _extract_gbp_pence(turn)
        if amounts:
            is_credit_budget = bool(
                re.search(r'\b(?:ai\s+(?:credit|budget|spend|spending|usage)|prepaid\s+credit|credit\s+(?:pack|budget|limit))\b', turn, re.I)
                and re.search(r'\b(?:hard\s+limit|limit|max(?:imum)?|budget|cap|only\s+(?:have|spend|want\s+to\s+spend)|'
                              r'can[\'’]?t\s+(?:spend|go)\s+(?:over|above|more)|under|within|stay\s+within|afford|buy)\b', turn, re.I)
                and not re.search(r'\b(?:starter|business\s+plan|scale|first\s+month|subscription)\b', turn, re.I)
            )
            if is_credit_budget:
                profile.credit_budget_pence = amounts[0]
            elif re.search(r'\b(?:budget|cover|afford|hard\s+limit|max(?:imum)?|total|spend|per\s+month|/month|monthly)\b', turn, re.I):
                profile.total_budget_pence = amounts[0]

        if re.search(r'\b(?:already\s+approved|existing\s+account|my\s+workspace|my\s+subscription|switch\s+(?:my\s+)?plan|upgrade\s+(?:my\s+)?plan)\b', turn, re.I):
            profile.existing_customer = True
    return profile


def _plan_fits_buyer(plan: dict[str, Any], profile: _BuyerProfile) -> bool:
    channels = plan['channels']
    return (int(plan['staff_accounts']) >= profile.staff_count
            and int(plan['locations']) >= profile.location_count
            and (not profile.wants_phone or 'phone' in channels)
            and (not profile.wants_whatsapp or 'whatsapp' in channels)
            and (not profile.wants_email or 'email' in channels))


def channel_consultation(question, history, depth, *, problem=False):
    """A short public needs assessment. Only continue a contiguous advice exchange."""
    text = ' '.join(question.lower().replace('’', "'").split()).rstrip('?.!')
    count = rf"(?:\d{{1,4}}|{_WORD_ALT})"
    if depth and re.fullmatch(count, text) and history and history[-1].get('role') == 'assistant':
        if history[-1].get('content', '').endswith('How many staff need access besides the owner?'):
            text += ' staff'
    advice = re.fullmatch(
        r"(?:(?:which|what) (?:v7 )?plan (?:would you recommend|should (?:i|we) (?:get|pick|choose)|"
        r"do (?:i|we) need|is (?:best|right) for (?:me|us)|fits? (?:me|us))|"
        r"(?:(?:can|could) you )?(?:recommend (?:me )?a plan|help (?:me|us) (?:choose|pick) a plan))", text)
    price = re.fullmatch(r"(?:and )?(?:how much(?: (?:is|would) (?:it|that|this)(?: be)?)?|"
                         r"how much does (?:it|that|this) cost|what(?:'s| is) the price|"
                         r"what (?:does|would) (?:it|that) cost)(?: (?:a|per) month)?", text)
    objection = re.fullmatch(r"(?:(?:that(?:'s| is)|it(?:'s| is)) )?too (?:expensive|much|pricey|steep)|"
                             r"(?:is there )?(?:anything|something) cheaper|can (?:we|i) (?:pay less|go cheaper)", text)
    # Match the entire answer. Questions about refunds, setup, pricing exceptions,
    # integrations or multiple tasks still go through the usual policy paths.
    capacity = rf"{count} (?:staff(?: accounts?)?|employees?|people|locations?|branches?|sites?)"
    channel = r"(?:whats ?app|e-?mail|phone(?: calls?| answering)?|calls?|website(?: chat)?|web chat)"
    need = re.fullmatch(
        r"(?:(?:actually|sorry|instead|and|what if)[, ]+)?(?:(?:i|we) (?:only |just )?(?:want|need|have|use) )?"
        rf"(?:(?:only|just|no|without) )?(?:{channel}|{capacity})"
        rf"(?:(?:, | and | plus | & )(?:{channel}|{capacity})){{0,4}}(?: only| too| instead| please)?", text)
    if not (problem or advice or (need and (depth or re.search(r'\b(?:need|want)\b', text)))
            or (depth and (price or objection))):
        return None

    prior = _recent_buyer_questions(history, full_session=True)[-depth:] if depth else []
    def normalized(turn):
        if re.fullmatch(count, turn.lower().strip().rstrip('.!')):
            turn = turn.strip().rstrip('.!') + ' staff'
        turn = re.sub(r'\b(?:phone(?: calls?| answering)?|calls?)\b', 'phone calls', turn, flags=re.I)
        turn = re.sub(r'\be-?mail\b', 'email handling', turn, flags=re.I)
        return re.sub(r'\b(?:web chat|website(?: chat)?)\b', 'website chat', turn, flags=re.I)

    turns = [normalized(t) for t in [*prior, text]]
    profile = _extract_buyer_profile(turns[-1], [{'role': 'user', 'content': t} for t in turns[:-1]],
                                     full_session=True)
    website = any(re.search(r'\bwebsite chat\b', t, re.I) for t in turns)
    if not (profile.wants_whatsapp or profile.wants_phone or profile.wants_email or website):
        return ("Where do you need help answering customers, on your website, WhatsApp, email or calls?", '')
    plans = sorted((p for p in public_plans() if p['purchasable']), key=lambda p: p['monthly_pence'])
    plan = next((p for p in plans if _plan_fits_buyer(p, profile)), None)
    if not plan:
        return ("I can't match all of those requirements to an available plan. "
                "The team can check what would work for you.", 'platform_contact')
    name = plan['name']
    cost = f"{_money(plan['monthly_pence'])} per month before applicable tax"
    needs = [label for wanted, label in (
        (profile.wants_phone, 'experimental phone answering'), (profile.wants_whatsapp, 'WhatsApp'),
        (profile.wants_email, 'email'), (website, 'website chat')) if wanted]
    if profile.staff_count:
        needs.append(f"{profile.staff_count} staff account" + ('s' if profile.staff_count != 1 else ''))
    if profile.location_count:
        needs.append(f"{profile.location_count} location" + ('s' if profile.location_count != 1 else ''))
    fit = ', '.join(needs[:-1]) + ' and ' + needs[-1] if len(needs) > 1 else needs[0]
    extras = "The plan includes AI credit each paid month."
    if profile.wants_whatsapp or profile.wants_phone:
        extras += " You'll need your own business number and provider setup. Provider charges are separate."
    if problem:
        return (f"With {name}, the assistant can answer routine enquiries using your business information "
                f"while you're busy. It covers {fit} for {cost}. {extras} "
                "Which question do customers ask most often?", '')
    if price:
        return f"{name} is {cost}. {extras}", ''
    if objection:
        cheaper = [p for p in plans if p['monthly_pence'] < plan['monthly_pence']]
        lead = f"{name} is the lowest-priced available plan covering {fit}."
        if not cheaper:
            return lead + " What monthly budget did you have in mind?", ''
        alternative = cheaper[-1]
        gaps = []
        if profile.staff_count > alternative['staff_accounts']:
            gaps.append(f"only {alternative['staff_accounts']} staff accounts")
        if profile.location_count > alternative['locations']:
            locations = alternative['locations']
            gaps.append(f"a limit of {locations} location" + ('s' if locations != 1 else ''))
        gaps.extend('no ' + label for key, label, wanted in (
            ('phone', 'phone answering', profile.wants_phone), ('whatsapp', 'WhatsApp', profile.wants_whatsapp),
            ('email', 'email', profile.wants_email)) if wanted and key not in alternative['channels'])
        reason = ', '.join(gaps[:-1]) + ' and ' + gaps[-1] if len(gaps) > 1 else gaps[0]
        return (f"{lead} {alternative['name']} has {reason}. "
                "What could you be flexible on?", '')
    if depth and re.fullmatch(rf"{capacity}(?: and {capacity})?", text):
        last = history[-1].get('content', '') if history and history[-1].get('role') == 'assistant' else ''
        if name in last and cost in last and extras in last:
            return (f"{name} covers {fit}. You have room for up to {plan['staff_accounts']} staff accounts "
                    "besides the owner.", '')
        return (f"For {fit}, {name} is the lowest-priced fit at {cost}. {extras}", '')
    lead = f"I'd start with {name}. It covers {fit} for {cost}."
    if not profile.staff_count:
        return f"{lead} {extras} How many staff need access besides the owner?", ''
    return f"{lead} {extras}", ''


def _evaluate_plan_fit(
    profile: _BuyerProfile,
    plans: list[dict[str, Any]],
    packs: list[dict[str, Any]],
    *,
    include_keep_number: bool = False,
) -> tuple[dict[str, Any] | None, str, str]:
    """Mathematically pick the lowest plan satisfying ALL stated staff, location, and channel needs."""
    max_staff_supported = max(int(p['staff_accounts']) for p in plans)
    max_locs_supported = max(int(p['locations']) for p in plans)
    min_pack_credit = packs[0]['credit_pence']
    min_pack_pence = packs[0]['subtotal_pence']

    if profile.staff_count > max_staff_supported or profile.location_count > max_locs_supported:
        top = plans[-1]
        reason = (
            f'{profile.staff_count} staff accounts' if profile.staff_count > max_staff_supported
            else f'{profile.location_count} locations'
        )
        reply = (
            f'None of our three standard public plans covers {reason} — our largest public plan is '
            f'{top["name"]} ({_money(top["monthly_pence"])}/month before applicable tax), which covers up to '
            f'{top["locations"]} locations and {top["staff_accounts"]} staff accounts plus the business owner.\n\n'
            'Contact the Vertex Seven team using the button below so we can discuss your setup.'
        )
        return None, reply, 'platform_contact'

    chosen = next((plan for plan in plans if _plan_fits_buyer(plan, profile)), plans[-1])

    starter, business, scale = plans[0], plans[1], plans[-1]
    if chosen['id'] == 'scale':
        if profile.staff_count > int(business['staff_accounts']):
            lead = (
                f'Scale ({_money(scale["monthly_pence"])}/month before applicable tax) is the right fit for '
                f'{profile.staff_count} staff — Starter only supports {starter["staff_accounts"]} staff accounts and '
                f'Business supports {business["staff_accounts"]}, while Scale covers up to {scale["staff_accounts"]} '
                'staff accounts plus the business owner.'
            )
        elif profile.location_count > int(business['locations']):
            lead = (
                f'Scale ({_money(scale["monthly_pence"])}/month before applicable tax) is the right fit for '
                f'{profile.location_count} locations — Starter covers {starter["locations"]} location and Business '
                f'covers {business["locations"]}, while Scale covers up to {scale["locations"]} locations.'
            )
        else:
            lead = (
                f'Scale ({_money(scale["monthly_pence"])}/month before applicable tax) is the right fit if you want '
                'experimental phone calling alongside website chat, email and WhatsApp.'
            )
        details = (
            f'• Includes: {scale["channel_summary"].lower()}, up to {scale["locations"]} locations and '
            f'{scale["staff_accounts"]} staff accounts plus the business owner.\n'
            f'• AI credit: £{scale["included_ai_credit_pence"] // 100} included each paid month. WhatsApp or phone needs your own business number '
            'plus Meta/Twilio provider setup.\n'
            '• Next step: apply first with no payment taken — choose your plan after approval.'
        )
    elif chosen['id'] == 'business':
        if profile.staff_count > int(starter['staff_accounts']):
            lead = (
                f'Business ({_money(business["monthly_pence"])}/month before applicable tax) is the right fit for '
                f'{profile.staff_count} staff — Starter is limited to {starter["staff_accounts"]} staff accounts, '
                f'while Business covers up to {business["staff_accounts"]} staff accounts plus the business owner.'
            )
        elif profile.location_count > int(starter['locations']):
            lead = (
                f'Business ({_money(business["monthly_pence"])}/month before applicable tax) is the right fit for '
                f'{profile.location_count} locations — Starter is limited to {starter["locations"]} location, while '
                f'Business covers up to {business["locations"]} locations.'
            )
        elif profile.wants_email and not profile.wants_whatsapp:
            lead = (
                f'Business ({_money(business["monthly_pence"])}/month before applicable tax) is the cheapest plan '
                'with website chat and email handling. You do not need to connect WhatsApp.'
            )
        else:
            lead = (
                f'Business ({_money(business["monthly_pence"])}/month before applicable tax) is the right fit if you '
                f'need WhatsApp or email support, or up to {business["locations"]} locations and '
                f'{business["staff_accounts"]} staff accounts plus the business owner.'
            )
        details = (
            f'• Includes: {business["channel_summary"].lower()}, up to {business["locations"]} locations and '
            f'{business["staff_accounts"]} staff accounts plus the business owner.\n'
            f'• AI credit: £{business["included_ai_credit_pence"] // 100} included each paid month. If you choose to connect '
            'WhatsApp, you will need your own business number and Meta or Twilio setup.\n'
            '• Next step: apply first with no payment taken — choose your plan after approval.'
        )
    else:
        lead = (
            f'Starter ({_money(starter["monthly_pence"])}/month before applicable tax) is the right fit for a small '
            'business that needs website chat and WhatsApp.'
        )
        details = (
            f'• Includes: website chat and WhatsApp, {starter["locations"]} location, and up to {starter["staff_accounts"]} staff '
            f'accounts plus the business owner (no need for {_money(business["monthly_pence"])}/month Business unless '
            'you want email or more staff/locations).\n'
            f'• AI credit: £{starter["included_ai_credit_pence"] // 100} included each paid month. After approval, a 14-day trial '
            'includes £1 of free AI credit. The first subscription charge is taken when the trial ends unless you cancel.\n'
            '• Next step: apply first with no payment taken — choose your plan after approval.'
        )

    paragraphs = [lead, details]
    min_total = chosen['monthly_pence']
    if profile.total_budget_pence is not None and profile.total_budget_pence < min_total:
        paragraphs.append(
            f'Note on budget: {_money(profile.total_budget_pence)} will not cover {chosen["name"]} '
            f'({_money(chosen["monthly_pence"])}/month before applicable tax).'
        )
    if include_keep_number:
        paragraphs.append(
            'Yes — you keep and bring your own business phone number (or rent one from a provider) for WhatsApp on '
            'Business or Scale, or experimental phone calling on Scale (number rental and Meta/Twilio charges are separate).'
        )
    dest_id = ('platform_plan_' + chosen['id']) if profile.existing_customer else 'platform_apply'
    return chosen, '\n\n'.join(paragraphs), dest_id


def _cheapest_pack() -> int:
    from service.ai_budget import customer_pack_options
    return min(int(pack['subtotal_pence']) for pack in customer_pack_options())


def _credit_budget_reply(cap_pence: int, packs: list[dict[str, Any]]) -> str:
    min_pack_pence = packs[0]['subtotal_pence']
    min_pack_str = f"{_money(packs[0]['credit_pence'])} of credit for {_money(min_pack_pence)}"
    pack_list = _pack_prices(packs)
    cap_label = _money(cap_pence)
    control = (
        '• Hard cap: paid AI replies pause automatically when credit runs out — no automatic overage charges.\n'
        '• Stretch further: pick a lower-cost model in AI Budget and keep business instructions concise.'
    )
    if packs[0]['credit_pence'] <= cap_pence < min_pack_pence:
        return (
            f'A {cap_label} limit is just short: the smallest prepaid pack is {min_pack_str} before applicable tax. '
            f'If {_money(min_pack_pence)} works for you, load that one pack and keep automatic recharge turned off '
            '(it is off by default).\n\n' + control
        )
    if cap_pence < min_pack_pence:
        return (
            f'No — you cannot buy a prepaid AI credit pack within a {cap_label} limit.\n\n'
            f'• Smallest starting pack: {min_pack_str} before applicable tax (packs are {pack_list}).\n'
            '• Auto-recharge note: optional £5 automatic recharge only tops up an active balance after you '
            'authorise a saved card — it is not a standalone starting pack.'
        )
    return (
        f'To stay within a {cap_label} AI budget, load one prepaid pack ({min_pack_str} is the smallest) and keep automatic '
        'recharge turned off (it is off by default).\n\n' + control
    )


def _finalize_buyer_reply(text: str, destination_id: str, question: str) -> tuple[str, str]:
    if _wants_brief(question):
        return _first_sentence(text), destination_id
    return text, destination_id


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
            'Each paid month includes AI credit for the plan. Extra AI credit can be bought if needed. Existing assistance payments are not refunded and discounts do not stack. '
            'Sign in to Account & security or Subscription to share or accept a referral.')


_FIT_PLAN = frozenset("plan plans subscription subscriptions tier tiers package packages membership memberships".split())
_FIT_CHOICE = frozenset("fit fits fitting choose pick recommend recommended suggest best right suit suits suitable enough".split())
_FIT_QUESTION = frozenset("which what should would could".split())
_FIT_OTHER = frozenset("apply signup cancel refund invoice receipt manage upgrade downgrade annual yearly upfront".split())
_FIT_VOLUME = re.compile(r"\b[\d,]+\s+(?:inbound\s+)?(?:messages?|enquir(?:y|ies)|inquir(?:y|ies)|chats?)\b", re.I)


def _whatsapp_offer_purpose(question: str, prior: list[str]) -> str:
    """Classify the latest goal; a catalogue noun by itself is not a recommendation."""
    words = set(re.findall(r"[a-z]+", question.casefold()))
    if words & _FIT_OTHER or re.search(r'\b(?:first\s+month|all[- ]in|budget|afford|under\s+£)\b', question, re.I):
        return 'other'
    if words & {'compare', 'comparison', 'versus', 'vs', 'differences'}:
        return 'compare'
    explicit = bool(words & _FIT_PLAN)
    referenced = bool(words & {'one', 'ones', 'option', 'options'}) and any(
        set(re.findall(r"[a-z]+", turn.casefold())) & _FIT_PLAN for turn in prior[-2:])
    decision = bool(words & _FIT_CHOICE or (
        words & _FIT_QUESTION and words & {'need', 'get', 'go', 'take', 'buy'}))
    if (explicit or referenced) and decision and (
            words & _FIT_QUESTION or words & {'recommend', 'suggest', 'best', 'enough', 'fits', 'suits'}):
        return 'fit'
    return 'catalogue' if explicit else 'other'


def _whatsapp_fit_reply(question: str, history, plans, packs):
    profile = _extract_buyer_profile(question, history)
    wants_channel = profile.wants_phone or profile.wants_whatsapp or profile.wants_email
    if not (profile.staff_count or profile.location_count or wants_channel or _WEBSITE_ONLY.search(question)):
        return 'Which channels do you need: just website chat, or also WhatsApp, email or phone?', ''
    chosen, _, _ = _evaluate_plan_fit(profile, plans, packs)
    if chosen is None or not chosen['purchasable']:
        top = plans[-1]
        return (f"None of the standard plans open for new subscriptions covers what you listed. "
                f"{top['name']} supports up to {top['locations']} locations and {top['staff_accounts']} staff accounts. "
                f"Talk to the team about {top['name']} and whether they can support your setup.", 'platform_contact')
    requirements = []
    if profile.location_count:
        requirements.append(f'{profile.location_count} location' + ('s' if profile.location_count != 1 else ''))
    if profile.staff_count:
        requirements.append(f'{profile.staff_count} staff account' + ('s' if profile.staff_count != 1 else ''))
    requirements += [label for enabled, label in (
        (profile.wants_whatsapp, 'WhatsApp'), (profile.wants_email, 'email'),
        (profile.wants_phone, 'experimental phone calling')) if enabled]
    requirements_summary = ', '.join(requirements) or 'website chat'
    reply = (f"Based on {requirements_summary}, I’d start with {chosen['name']} "
             f"({_money(chosen['monthly_pence'])}/month).")
    if any(_FIT_VOLUME.search(turn) for turn in [*_recent_buyer_questions(history), question]):
        reply += ' Your message volume affects how much prepaid AI credit you may need; it doesn’t decide the subscription tier.'
    if chosen['id'] != 'scale' and not profile.wants_phone:
        reply += ' Do you also need the assistant to answer phone calls?'
    return reply, ''


def automatic_buyer_response(question: str, knowledge: dict | None, history=None, *,
                             track_selection=False, whatsapp_buyer_fit=False) -> tuple[str, str] | None:
    """Return (reply, destination_id) from authoritative live V7 platform terms."""
    if not knowledge or re.search(r'\b(?:referr?al|refer|discount\w*|coupon\w*|promo(?:tion)?\w*|codes?)\b',
                                  question, re.I):
        return None

    from service.ai_budget import customer_pack_options
    plans = public_plans()
    from service.usage_policy import resolve
    answer = resolve(question, _recent_buyer_questions(history), knowledge.get('usage_policy'))
    if answer:
        return answer, ''
    if whatsapp_buyer_fit and _whatsapp_offer_purpose(question, _recent_buyer_questions(history)) == 'fit':
        return _whatsapp_fit_reply(question, history, plans, customer_pack_options())
    from service.buyer_scope import short_buyer_answer
    scoped = short_buyer_answer(question, plans, _recent_buyer_questions(history, full_session=track_selection), _money,
                                track_selection=track_selection)
    if scoped:
        return scoped
    packs = customer_pack_options()

    def named_plan(name: str):
        return next((plan for plan in plans if plan['name'].lower() == name.lower()), None)

    rejected_plan = re.compile(
        r'\b(?:not|forget|instead\s+of|rather\s+than)\s+(?:the\s+)?(starter|business|scale)\b',
        re.I,
    )

    # "I run a small business" describes the buyer, not a request for Business.
    def explicit_plan(text: str):
        text = rejected_plan.sub(' ', text)
        if re.search(r'\bstarter\b', text, re.I):
            return named_plan('Starter')
        for name in ('Business', 'Scale'):
            label = re.escape(name)
            if (re.fullmatch(r'\s*' + label + r'\s*[?.!]?\s*', text, re.I)
                    or re.search(r'\b' + label + r'\s+(?:plan|tier|package)\b', text, re.I)
                    or re.search(r'\b(?:for|on|with|about|choose|buy|select|is|cover)\s+' + label
                                 + r'(?=\s*(?:[?.!,]|$)|\s+(?:in|per|monthly|open|closed|available|plan|with)\b)', text, re.I)):
                return named_plan(name)
        return None

    def plan_in_context() -> dict[str, Any] | None:
        for turn in (question, *reversed(_recent_buyer_questions(history))):
            named = explicit_plan(turn)
            if named is not None:
                return named
            if _WEBSITE_ONLY.search(turn):
                # The buyer narrowed what they want priced. An earlier tier
                # is not a preference unless they name it again.
                return None
        return None

    # 1) Live human takeover and/or quote & callback capture (supports combined questions!).
    live_takeover = bool(
        re.search(
            r'\b(?:live\s+(?:human\s+)?takeover|take\s*over\s+(?:the\s+|a\s+|this\s+)?(?:live\s+|same\s+)?(?:chat|conversation)|'
            r'jump\s+in(?:to)?\s+(?:the\s+|a\s+|this\s+)?(?:same\s+|live\s+)?(?:chat|conversation)|'
            r'join\s+(?:the\s+|a\s+|this\s+|in\s+on\s+)?(?:the\s+|a\s+|this\s+)?(?:same\s+|live\s+)?(?:chat|conversation)|'
            r'(?:receptionist|staff|employee|team\s+member|someone\s+(?:on|from)\s+(?:my|our)\s+team|my\s+team|human|agent)\s+'
            r'(?:can|could|would|will|may|able\s+to)?\s*(?:join|take\s*over|jump\s+in(?:to)?|step\s+in(?:to)?|hop\s+in(?:to)?|reply\s+in(?:side)?)\s+'
            r'(?:the\s+|a\s+|this\s+)?(?:same\s+|live\s+)?(?:chat|conversation|window|in)?|'
            r'live\s+chat\s+handoff|live\s+agent\s+takeover)\b',
            question,
            re.I,
        )
    )
    quote_example_q = bool(
        re.search(r'\b(?:quote[- ]?form|enquiry[- ]?form|quote)\b', question, re.I)
        and re.search(r'\b(?:example|demo|try\s+(?:it|one)|test\s+(?:it|one)|show\s+me|interactive|see\s+(?:an?|the)\s+example)\b', question, re.I)
    )
    contact_detail_capture = bool(
        re.search(r'\b(?:collect|capture|ask\s+for|take|save|record|gather)\b', question, re.I)
        and re.search(r'\b(?:postcodes?|phone\s+numbers?|(?:contact|job|customer|the)\s+details?)\b',
                      question, re.I)
        and re.search(r'\b(?:quote|estimate|callback|enquiry|inquiry)\b', question, re.I)
    )
    quote_capture_q = bool(
        not quote_example_q
        and (
            (contact_detail_capture or re.search(
                r'\b(?:quote\s+(?:request|enquiry|inquiry|form)|collect\s+(?:a\s+)?(?:\w+\s+)?(?:quote|callback)|'
                r'capture\s+(?:a\s+)?(?:\w+\s+)?(?:quote|callback)|take\s+(?:a\s+)?(?:\w+\s+){0,2}(?:quote|callback)|'
                r'boiler\s+quote|job\s+quote|estimate\s+(?:request|enquiry)|'
                r'(?:can|could|does|will)\s+(?:it|v7|the\s+(?:chat|widget|bot|assistant))\s+(?:also\s+)?(?:take|collect|capture|handle|pass|queue)\s+'
                r'(?:a\s+)?(?:\w+\s+){0,3}(?:quote|callback|enquiry))\b',
                question,
                re.I,
            ))
            and not re.search(r'\b(?:checkout\s+quote)\b', question, re.I)
        )
    )
    if live_takeover and quote_capture_q:
        reply = (
            'Yes to both: V7 collects the enquiry once you turn on quote or callback requests, and on Business and '
            'Scale your team can take over the chat.\n\n'
            '• Quote & callback capture: collects name, contact details and job description (such as boiler details '
            'or postcode) and saves it in Sales & Customers for your team to follow up; nothing is booked or charged automatically.\n'
            '• Staff takeover: ' + _TAKEOVER_DETAIL + ' Starter does not include it, so your team follows up from '
            'the saved request by phone or email.'
        )
        return _finalize_buyer_reply(reply, 'platform_quote_example', question)
    if live_takeover:
        reply = (
            'Yes — on Business and Scale, your staff can take over a website or WhatsApp chat.\n\n'
            '• How it works: ' + _TAKEOVER_DETAIL + '\n'
            '• On Starter: not included. V7 shares your team’s contact details or captures a quote or callback request '
            'in your workspace so your staff can follow up by email or phone.'
        )
        return _finalize_buyer_reply(reply, 'platform_contact', question)

    # 2) Cancellation timing and unused AI credit.
    cancellation_q = bool(
        re.search(r'\b(?:cancel\w*|cancellation|stop\s+(?:my\s+|the\s+)?(?:plan|subscription|widget))\b', question, re.I)
        or (re.search(r'\b(?:unused|remaining|leftover|unspent)\s+(?:ai\s+)?(?:credit|balance|funds|money)\b', question, re.I))
        or (re.search(r'\b(?:refund\w*)\b', question, re.I)
            and re.search(r'\b(?:credit|balance|cancel\w*|subscription|plan|unused)\b', question, re.I))
    )
    if cancellation_q:
        reply = (
            'Cancel renewal anytime in Subscription (via Stripe) — your plan and chat widget keep working until the '
            'end of your current paid billing period.\n\n'
            '• Timing exception: access can end earlier only for a policy breach or disputed charge.\n'
            '• Unused included AI credit: does not roll over and expires when the paid period or subscription ends.\n'
            '• Unused prepaid AI credit that was purchased: carries forward while active, is non-transferable, and is not refunded at '
            'our discretion on cancellation (statutory rights and billing-error corrections remain unaffected — email '
            'support@vertex-seven.com for billing questions).'
        )
        return _finalize_buyer_reply(reply, 'platform_credit_terms', question)

    # 3) Quote-form example request (distinguish from general quote capture).
    if quote_example_q:
        reply = (
            'There isn’t an interactive quote form you can submit in this public Vertex Seven demo, because it is set '
            'up to answer questions about V7 itself.\n\n'
            '• Walkthrough: open “From a question to a quote request” below to see the 3-step boiler quote flow '
            '(illustrated walkthrough, not a live form).'
        )
        return _finalize_buyer_reply(reply, 'platform_quote_example', question)

    # 4) Quote / callback enquiry capture capability (e.g. boiler quote for a plumber).
    if quote_capture_q:
        reply = (
            'Yes — once you turn on quote or callback requests in your workspace, the chat can collect a quote enquiry '
            'for a callback directly from visitors.\n\n'
            '• What it collects: checks your saved services and areas, then captures the customer’s name, contact '
            'details and job description. Visitors can leave a callback number and include a postcode in the job details.\n'
            '• Where it goes: saved under Sales & Customers in your workspace for your team to call or email back '
            'to follow up — nothing is booked or charged automatically.'
        )
        return _finalize_buyer_reply(reply, 'platform_quote_example', question)

    # 5) Fixing a wrong price or bad AI answer yourself.
    website_sync_q = bool(
        re.search(r'\b(?:pick\s+up\s+(?:website|site|price)\s+changes|update\w*\s+automatically|'
                  r'automatically\s+(?:update|sync|refresh|pick\s+up)|(?:pick\s+(?:it\s+)?up|sync\w*|refresh\w*)\s+automatically|keep\s+(?:my\s+)?prices?\s+(?:current|up\s+to\s+date)|'
                  r'if\s+i\s+change\s+(?:my\s+)?(?:website|prices?|a\s+price))\b', question, re.I)
    )
    fix_answer_q = bool(
        re.search(r'\b(?:wrong\s+price|old\s+price|stale\s+price|out[- ]of[- ]date\s+price|quoted\s+the\s+wrong|'
                  r'incorrect\s+price|bad\s+answer|wrong\s+answer|'
                  r'fix\s+(?:a\s+|an\s+|the\s+)?(?:bad|wrong|incorrect)\s+(?:answer|price|reply)|'
                  r'if\s+it\s+(?:quotes?|gives?|says?)\s+(?:the\s+)?wrong)\b', question, re.I)
    )
    if fix_answer_q:
        reply = (
            'You can fix a wrong price or bad answer yourself in your V7 workspace in three quick steps — you do not '
            'need paid setup assistance.\n\n'
            '1. Update the saved price in Catalogue / Services.\n'
            '2. Remove or update any older conflicting price in your FAQs or imported website pages.\n'
            '3. Retest the exact question in Test your assistant to confirm the updated reply.'
        )
        if website_sync_q:
            reply = ('No — a public website import does not sync automatically; refresh it in your V7 workspace.\n\n'
                     + reply)
        return _finalize_buyer_reply(reply, 'platform_contact', question)

    # 6) Automatic website updates / keeping prices current.
    if website_sync_q:
        reply = (
            'No — a public website import does not pick up website changes automatically.\n\n'
            'When your prices or services change, click refresh in your V7 workspace to re-import your site, or edit '
            'the saved price directly in Catalogue / Services. Scheduled automatic sync is only available for supported '
            'store or feed connections under Data Sources & Sync.'
        )
        return _finalize_buyer_reply(reply, 'platform_apply', question)

    # 7) Non-technical WordPress / website installation (plain owner English, stated once).
    wordpress_install_q = bool(
        re.search(r'\b(?:word\s*press|don[\'’]t\s+know\s+how\s+to\s+edit|not\s+technical|non[- ]?technical)\b', question, re.I)
        and re.search(r'\b(?:install\w*|add\w*|edit\w*|put|embed|widget|chat|website|site|setup|set\s*up)\b', question, re.I)
        and not re.search(r'\b(?:setup\s+assistance|setup\s+help|guided\s+setup)\b', question, re.I)
    )
    if wordpress_install_q:
        reply = (
            'You can paste one short chat script from your V7 workspace into WordPress, Shopify, Wix or Squarespace. '
            'The workspace includes step-by-step owner guides for those site builders.\n\n'
            'If someone else manages the website, you can forward the same copy-ready instructions. Vertex Seven does '
            'not log into WordPress or install the chat for you.'
        )
        return _finalize_buyer_reply(reply, 'platform_apply', question)

    # 8) Talking to someone / contacting Vertex Seven (always returns clickable Contact button).
    contact_v7_q = bool(
        re.search(r'\b(?:how\s+(?:do|can)\s+i\s+(?:talk|speak|contact|reach|email)\s+(?:to\s+|with\s+)?(?:someone|a\s+human|a\s+person|your\s+team|vertex\s*seven|v7|you)|'
                  r'(?:talk|speak)\s+to\s+(?:someone|a\s+human|a\s+person|your\s+team|sales)|'
                  r'contact\s+(?:vertex\s*seven|your\s+team|sales|support))\b', question, re.I)
        and not re.search(r'\b(?:live\s+takeover|receptionist|my\s+staff|my\s+team)\b', question, re.I)
    )
    callback_v7_q = bool(
        re.search(r'\b(?:callback|(?:call|ring|phone)\s+(?:me|us)(?:\s+back)?)\b', question, re.I)
        and re.search(r'\b(?:vertex\s*seven|v7\s+team|your\s+team|your\s+sales\s+team)\b', question, re.I)
    )
    if callback_v7_q:
        reply = (
            'Use the Contact Vertex Seven button below to ask for a callback. '
            'Leave your number and a good time to reach you in the enquiry; this chat does not book a call.'
        )
        return _finalize_buyer_reply(reply, 'platform_contact', question)
    if contact_v7_q:
        reply = (
            'You can reach the Vertex Seven team using the Contact Vertex Seven button below, or email '
            'info@vertex-seven.com (and support@vertex-seven.com for billing or account help).\n\n'
            'Opening the contact page gives you our enquiry form so a member of our team can reply directly by email.'
        )
        return _finalize_buyer_reply(reply, 'platform_contact', question)

    # 9) Free option / free trial -> link directly to live demo (/#demo).
    free_demo_q = bool(
        re.search(r'\b(?:free\s+(?:option|plan|tier|trial|version|demo)|try\s+(?:it\s+)?(?:for\s+)?free|'
                  r'is\s+(?:there\s+)?a\s+free|live\s+demo|public\s+demo)\b', question, re.I)
    )
    if free_demo_q:
        reply = (
            'After business approval, a 14-day trial includes £1 of free AI credit. A card is required to start the trial, '
            'and the first subscription charge is taken when the trial ends unless you cancel.\n\n'
            'You can also try the live V7 assistant on our homepage for free right now. Applying is free and no payment '
            'is taken until your business is approved.'
        )
        return _finalize_buyer_reply(reply, 'platform_demo', question)

    # 10) Scale open / applying vs paying clarity.
    direct_checkout = re.search(
        r'\b(?:(?:can|could|may|(?:how|where)\s+(?:do|can))\s+(?:i|we)|'
        r'(?:i|we)\s+(?:want|would\s+like)\s+to)\s+(?:subscribe\s+to|pay\s+for|buy|purchase)\s+'
        r'(?:the\s+)?(starter|business|scale)(?=\s*(?:[?.,!]|$|\b(?:today|now|without|after|plan|tier)\b))',
        question, re.I,
    )
    if (direct_checkout and not _extract_gbp_pence(question)
            and not re.search(r'\b(?:price|cost|how\s+much|first[- ]month|upfront)\b', question, re.I)):
        checkout_plan = named_plan(direct_checkout.group(1))
        buyer = _extract_buyer_profile(question, history)
        if checkout_plan and not _plan_fits_buyer(checkout_plan, buyer):
            matching_plan, explanation, dest_id = _evaluate_plan_fit(buyer, plans, packs)
            if matching_plan is not None:
                explanation = f'{checkout_plan["name"]} does not meet the needs you listed.\n\n' + explanation
            return _finalize_buyer_reply(explanation, dest_id, question)
        if checkout_plan and not checkout_plan['purchasable']:
            return _finalize_buyer_reply(f'{checkout_plan["name"]} is not open for new subscriptions.',
                                         'platform_contact', question)
        if checkout_plan and re.search(r'\balready\s+(?:approved|accepted)\b', question, re.I):
            reply = (f'If your application is approved, sign in and choose {checkout_plan["name"]} in Subscription '
                     'to complete checkout. Applying by itself did not charge you.')
            return _finalize_buyer_reply(reply, 'platform_plan_' + checkout_plan['id'], question)
        return _finalize_buyer_reply(
            'Apply first. There is no payment when you apply; you can only choose a plan and pay in Subscription '
            'after your business has been approved.', 'platform_apply', question,
        )
    apply_or_scale_open_q = bool(
        (re.search(r'\bscale\b', question, re.I)
         and re.search(r'\b(?:open|closed|available|coming\s+soon|waitlist|apply|buy)\b', question, re.I)
         and not re.search(r'\b(?:first\s+month|how\s+much|cost|price)\b', question, re.I))
        or re.search(r'\b(?:does\s+applying\s+(?:take|charge)\s+payment|pay\s+when\s+(?:i\s+)?apply|'
                     r'apply(?:ing)?\s+vs\.?\s+buy(?:ing)?|how\s+does\s+applying\s+work)\b', question, re.I)
    )
    if apply_or_scale_open_q:
        live = [plan for plan in plans if plan['purchasable']]
        if not live or (re.search(r'\bscale\b', question, re.I)
                        and not any(p['id'] == 'scale' for p in live)):
            return 'That plan is not open for new subscriptions.', 'platform_contact'
        prices = [f"{p['name']} ({_money(p['monthly_pence'])}/month)" for p in live]
        listing = ', '.join(prices[:-1]) + ' and ' + prices[-1] if len(prices) > 1 else prices[0]
        prefix = 'All three plans — ' if len(live) == len(plans) == 3 else 'Available plans — '
        reply = (
            f'{prefix}{listing} — are open, and '
            'applying takes no payment.\n\n'
            'Submitting an application sends your business details for approval first; once approved, you sign in, '
            'choose your plan, and complete checkout in Subscription.'
        )
        return _finalize_buyer_reply(reply, 'platform_apply', question)

    # Short, customer-facing signup requests are not channel setup or pricing questions.
    signup_question = re.search(
        r'\b(?:a\s+place\s+to\s+sign[ -]?up|sign[ -]?up\s+link|'
        r'(?:(?:how|where|we[’\x27]re)\s+(?:(?:do|can|could)\s+)?(?:i|we)\s+|'
        r'i\s+(?:want|would\s+like)\s+to\s+)'
        r'(?:sign[ -]?up|apply|subscribe(?!\s+to\b)|get\s+(?:a|the)\s+subscription|'
        r'(?:buy|purchase)\s+(?:a|the)\s+subscription))\b',
        question, re.I,
    )
    if signup_question and not re.search(
        r'\b(?:pricing|price|cost|how\s+much|set\s*up|whatsapp|meta|'
        r'install|connect|cancel|refund|invoice|renew|log\s*in|already\s+approved)\b', question, re.I,
    ):
        return _finalize_buyer_reply(
            'Apply for V7 first. Applying is free. After approval, sign in to choose a plan and pay in Subscription.',
            'platform_apply', question,
        )

    # 11) What works without AI credit / when credit runs out.
    no_paid_ai = bool(re.search(
        r'\b(?:no|without)\s+(?:(?:optional|paid|prepaid)\s+)*(?:(?:ai\s+)?credits?|ai\s+replies|paid\s+replies)\b',
        question, re.I,
    ))
    price_in_question = bool(re.search(
        r'\b(?:first[- ]month|month\s+one|upfront|price|cost|budget|total|afford|enough|cover)\b', question, re.I,
    ))
    no_credit_q = bool(
        re.search(
            r'\b(?:without\s+(?:(?:paid|prepaid)\s+)?(?:ai\s+)?credit|no\s+(?:ai\s+)?credit|'
            r'(?:runs?\s+out\s+of|out\s+of)\s+(?:(?:paid|prepaid)\s+)?(?:ai\s+)?credit|'
            r'(?:credit|balance)\s+(?:runs?\s+out|hits?\s+(?:0|£0|zero)|is\s+(?:0|£0|zero|empty))|'
            r'zero\s+credit)\b',
            question, re.I,
        )
    )
    one_time_topup = re.search(
        r'\btop[ -]?up\s+(?:by\s+)?(?:(?:just|only)\s+)?' + _GBP_AMOUNT
        + r'|' + _GBP_AMOUNT + r'\s+(?:one[- ]time\s+)?top[ -]?up\b',
        question, re.I,
    )
    stated_pack = re.search(
        _GBP_AMOUNT + r'\s+(?:of\s+)?(?:(?:prepaid\s+)?(?:ai\s+)?(?:credits?\b|top[ -]?up\b)|'
        r'(?:prepaid\s+)?ai\s+pack\b)', question, re.I,
    )
    requested_credit = (int(Decimal(stated_pack.group(1)) * 100) if stated_pack else
                        int(Decimal(one_time_topup.group(1) or one_time_topup.group(2)) * 100)
                        if one_time_topup else None)
    available_packs = [int(pack['credit_pence']) for pack in packs]
    pack_price = {int(pack['credit_pence']): int(pack['subtotal_pence']) for pack in packs}

    def unavailable_pack() -> tuple[str, str]:
        return _finalize_buyer_reply(
            f'There is no {_money(requested_credit or 0)} prepaid AI credit pack. Available packs are '
            + ', '.join(_money(value) for value in available_packs[:-1]) + f' and {_money(available_packs[-1])}.',
            'platform_credit_terms', question,
        )

    if one_time_topup and not re.search(r'\b(?:automatic|auto)[ -]?recharge\b', question, re.I):
        topup_pence = int(Decimal(one_time_topup.group(1) or one_time_topup.group(2)) * 100)
        if topup_pence < packs[0]['credit_pence']:
            reply = _credit_budget_reply(topup_pence, packs)
            if no_credit_q:
                reply += '\n\n' + knowledge['no_credit_behavior']
            return _finalize_buyer_reply(reply, 'platform_credit_terms', question)
    if no_credit_q and not (no_paid_ai and price_in_question):
        reply = (
            'When prepaid AI credit cannot cover the next paid reply, paid AI replies pause automatically with '
            'no automatic overage charges.\n\n'
            'Your assistant can still use saved business knowledge (such as FAQs, contact details and saved business '
            'information), and your workspace administrator receives a usage alert so you can top up manually '
            'whenever you choose.'
        )
        return _finalize_buyer_reply(reply, 'platform_credit_terms', question)

    # 12) Spending control / AI credit hard-budget check (e.g. "£5 hard limit for AI credit" or "stay within £10 for 50 enquiries").
    profile = _extract_buyer_profile(question, history)

    def pricing_plan() -> tuple[dict[str, Any] | None, str | None]:
        # A first-month quote must use the same capacity and channel rules as a recommendation.
        named = plan_in_context()
        if not (profile.staff_count or profile.location_count or profile.wants_email
                or profile.wants_whatsapp or profile.wants_phone):
            return named or plans[0], None
        fits, explanation, _ = _evaluate_plan_fit(profile, plans, packs)
        if fits is None:
            return None, explanation
        if named and not _plan_fits_buyer(named, profile):
            return fits, f'{named["name"]} does not meet the needs you listed; {fits["name"]} is the lowest plan that does.'
        return named or fits, None

    spending_amounts = _extract_gbp_pence(question)
    credit_budget_limit_q = bool(
        spending_amounts
        and re.search(r'\b(?:ai\s+(?:credit|budget|spend|spending|usage)|prepaid\s+credit|credit\s+(?:pack|budget|limit))\b', question, re.I)
        and re.search(r'\b(?:hard\s+limit|limit|max(?:imum)?|budget|cap|only\s+(?:have|spend|want\s+to\s+spend)|'
                      r'can[\'’]?t\s+(?:spend|go)\s+(?:over|above|more)|under|within|enough|buy|afford)\b', question, re.I)
        and not re.search(r'\b(?:starter|business\s+plan|scale|first[- ]month|subscription|total\s+this\s+month)\b',
                          question, re.I)
    )
    spending_cap_q = bool(
        credit_budget_limit_q
        or re.search(
            r'\b(?:stay\s+within|keep\s+(?:my\s+|ai\s+)?(?:spend|spending|cost|costs|budget)\s+(?:under|within|below|at)|'
            r'cap\s+(?:my\s+)?(?:ai\s+)?(?:spend|spending|budget)|limit\s+(?:my\s+)?(?:ai\s+)?(?:spend|spending|budget)|'
            r'control\s+(?:my\s+)?(?:ai\s+)?(?:spend|spending|budget)|'
            r'(?:within|under)\s+£\d+(?:\.\d{1,2})?\s+for\s+(?:around\s+|about\s+)?\d+\s+(?:enquir\w*|chat\w*|message\w*|conversation\w*))\b',
            question,
            re.I,
        )
    )
    if spending_cap_q:
        cap_pence = spending_amounts[0] if spending_amounts else packs[0]['subtotal_pence']
        reply = _credit_budget_reply(cap_pence, packs)
        return _finalize_buyer_reply(reply, 'platform_credit_terms', question)

    # 13) Direct yes/no affordability check (e.g. "Does £100 cover Starter with paid AI replies?").
    explicit_budget = _extract_total_budget_pence(question)
    affordability_q = bool(
        spending_amounts
        and (explicit_budget is not None
             or re.search(r'\b(?:cover|enough(?:\s+for)?|afford|sufficient\s+for|get\s+started\s+with)\b',
                          question, re.I))
        and (explicit_plan(question) or re.search(
            r'\b(?:starter|business\s+plan|scale|paid\s+ai|ai\s+(?:replies|credit)|plan|month)\b', question, re.I,
        ))
    )
    if affordability_q:
        plan, fit_note = pricing_plan()
        if plan is None:
            return _finalize_buyer_reply(fit_note or 'None of our standard plans meets those needs.', 'platform_contact', question)
        budget_pence = (explicit_budget if explicit_budget is not None else
                        next((amount for amount in spending_amounts if amount != requested_credit), spending_amounts[0]))
        dest_id = ('platform_plan_' + plan['id']) if (profile.existing_customer and plan['purchasable']) else 'platform_apply'
        if no_paid_ai:
            monthly_cost = int(plan['monthly_pence'])
            fits_budget = budget_pence >= monthly_cost
            reply = (f'{"Yes" if fits_budget else "No"} — {plan["name"]} costs {_money(monthly_cost)}/month '
                     f'before any applicable tax, without prepaid AI credit or optional guided setup. '
                     f'That {"fits" if fits_budget else "exceeds"} your {_money(budget_pence)} budget.')
            return _finalize_buyer_reply(reply + ('\n\n' + fit_note if fit_note else ''), dest_id, question)
        if requested_credit is not None and requested_credit not in available_packs:
            return unavailable_pack()
        if requested_credit is not None:
            total = plan['monthly_pence'] + pack_price[requested_credit]
            fits_budget = budget_pence >= total
            reply = (f'{"Yes" if fits_budget else "No"} — {plan["name"]} plus the {_money(requested_credit)} AI credit '
                     f'pack costs {_money(total)} before any applicable tax and optional setup, '
                     f'which {"fits" if fits_budget else "exceeds"} your {_money(budget_pence)} budget.')
            return _finalize_buyer_reply(reply + ('\n\n' + fit_note if fit_note else ''), dest_id, question)
        min_total = plan['monthly_pence']
        included = plan.get('included_ai_credit_pence', 0)
        if budget_pence < min_total:
            if _wants_brief(question) and re.search(r'\b(?:total|budget)\b', question, re.I):
                return (f'No — {plan["name"]} costs {_money(min_total)}/month, '
                        f'which is over your {_money(budget_pence)} budget.', dest_id)
            reply = (
                f'No — {_money(budget_pence)} does not cover {plan["name"]}.\n\n'
                f'{plan["name"]} is {_money(plan["monthly_pence"])}/month and includes {_money(included)} of AI credit each paid month, '
                f'before any applicable tax (without optional {_money(plan["setup_pence"])} setup assistance). '
                'This is an example, not a checkout quote.'
            )
        else:
            reply = (
                f'Yes — {_money(budget_pence)} covers {plan["name"]} ({_money(plan["monthly_pence"])}/month), which includes '
                f'{_money(included)} of AI credit each paid month ({_money(min_total)} before any applicable tax, '
                f'without optional {_money(plan["setup_pence"])} setup assistance). This is an example, not a checkout quote.'
            )
        if fit_note:
            reply += '\n\n' + fit_note
        return _finalize_buyer_reply(reply, dest_id, question)

    # 14) Keeping your existing business phone number (standalone or combined below).
    keep_number_q = bool(
        re.search(r'\b(?:keep\s+(?:my|our|the|existing)\s+(?:business\s+)?(?:phone\s+)?number|'
                  r'use\s+(?:my|our|existing)\s+(?:business\s+)?(?:phone\s+)?number|'
                  r'existing\s+(?:business\s+)?(?:phone\s+)?number|'
                  r'bring\s+(?:my|our)\s+own\s+(?:phone\s+)?number)\b', question, re.I)
    )

    # 15) Plan recommendation matched to ALL stated limits (staff, locations, channels) across current & prior turns.
    channel_lookup_q = bool(
        re.search(r'\b(?:which|what)\s+plans?\s+(?:includes?|has|have|comes?\s+with|supports?)\b', question, re.I)
    )
    plan_fit_signal = bool(
        (profile.staff_count > 0 or profile.location_count > 1)
        and re.search(
            r'\b(?:what\s+(?:do\s+(?:i|we)\s+need|would\s+(?:i|we)\s+need|plan|tier|package)|'
            r'can\s+(?:starter|business)\s+(?:work|cover|handle|support)|'
            r'will\s+(?:starter|business)\s+(?:work|cover|handle|support)|'
            r'is\s+(?:starter|business)\s+enough|need\s+(?:business|scale|a\s+plan))\b',
            question,
            re.I,
        )
    )
    recommend_q = bool(
        not channel_lookup_q
        and (
            plan_fit_signal
            or re.search(
                r'\b(?:which\s+(?:is\s+the\s+)?(?:cheapest\s+)?plan|what\s+plan|'
                r'cheapest\s+(?:plan|tier)\s+(?:(?:that\s+)?(?:fits?|works?|covers?|supports?)|for\s+(?:me|us))|'
                r'recommend\w*|best\s+plan|right\s+plan|right\s+fit|'
                r'plan\s+(?:do\s+(?:i|we)\s+need|should\s+(?:i|we)\s+(?:pick|choose|get|buy)|fits?)|'
                r'help\s+(?:me|us)\s+(?:choose|pick)\s+(?:a\s+)?plan)\b',
                question,
                re.I,
            )
        )
    )
    if recommend_q and not re.search(r'\b(?:first\s+month|upfront|initial\s+(?:payment|cost))\b', question, re.I):
        _, reply, dest_id = _evaluate_plan_fit(profile, plans, packs, include_keep_number=keep_number_q)
        if profile.credit_budget_pence is not None and profile.credit_budget_pence < packs[0]['credit_pence']:
            reply += '\n\n' + _credit_budget_reply(profile.credit_budget_pence, packs)
        return _finalize_buyer_reply(reply, dest_id, question)

    # 16) Authoritative channel, prepaid credit, first-month, and setup assistance questions.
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
    first = bool(re.search(r'\b(?:first[- ]month|month one|upfront|up front|to get started|initial (?:payment|cost)|'
                           r'startup cost)\b', question, re.I)
                 and (credit or re.search(r'\b(?:first[- ]month|month one|cost|total|pay|charge\w*|price|how much|payment)\b',
                                          question, re.I)))
    setup = bool(re.search(r'\b(?:setup assistance|setup help|guided setup|(?:do you|does v7|will you) '
                           r'(?:install|set up))\b', question, re.I))
    if not any((channel, credit, first, setup, keep_number_q)):
        return None
    if keep_number_q and not any((channel, credit, first, setup)):
        reply = (
            'Yes — you can keep and bring your own business phone number (or rent one from a provider) for WhatsApp '
            'on Business or Scale, or for experimental phone calling on Scale.\n\n'
            'WhatsApp connects through Meta or Twilio, and experimental phone calling uses call forwarding or '
            'Twilio/Meta; phone number rental and provider charges are billed separately from your V7 subscription.'
        )
        return _finalize_buyer_reply(reply, 'platform_plans', question)
    if setup and not any((channel, credit, first, keep_number_q)):
        return _finalize_buyer_reply(knowledge['implementation_support'], 'platform_plans', question)

    priced_plan: dict[str, Any] = plan_in_context() or plans[0]
    fit_note = None
    if first:
        fitted_plan, fit_note = pricing_plan()
        if fitted_plan is None:
            return _finalize_buyer_reply(fit_note or 'None of our standard plans meets those needs.', 'platform_contact', question)
        priced_plan = fitted_plan
    lines = []
    if keep_number_q:
        lines.append(
            'Yes — you can keep and bring your own business phone number (or rent one from a provider) for WhatsApp '
            'on every plan, or experimental phone calling on Scale; number rental and Meta/Twilio provider '
            'charges are separate.'
        )
    if first:
        if not priced_plan['purchasable']:
            lines.append(f"{priced_plan['name']} is not open for new subscriptions, so there isn’t a current first-month price to pay.")
        else:
            monthly = priced_plan['monthly_pence']
            if no_paid_ai:
                credit_price = 0
                lines.append(f"{priced_plan['name']} is {_money(monthly)} for the first month before applicable tax, "
                             "without prepaid AI credit or optional setup assistance.")
            else:
                if requested_credit is not None and requested_credit not in available_packs:
                    return unavailable_pack()
                included = int(priced_plan.get('included_ai_credit_pence') or 0)
                price_lead = f"{priced_plan['name']} is {_money(monthly)}/month"
                if requested_credit is None:
                    total_lead = f"including {_money(included)} of AI credit"
                    if _wants_brief(question):
                        lines.append(f"{price_lead}; {total_lead} in the first paid month before any applicable tax and optional setup.")
                    else:
                        lines.append(f"{price_lead} before applicable tax. "
                                     f"The first paid month includes {_money(included)} of AI credit. "
                                     "A 14-day trial after approval includes £1 of free AI credit. "
                                     "This is an example, not a checkout quote.")
                else:
                    if requested_credit not in available_packs:
                        return unavailable_pack()
                    credit_price = pack_price[requested_credit]
                    total_lead = f"with a {_money(requested_credit)} prepaid AI-credit pack ({_money(credit_price)}), that makes {_money(monthly + credit_price)}"
                    if _wants_brief(question):
                        lines.append(f"{price_lead}; {total_lead} in the first month before any applicable tax and optional setup.")
                    else:
                        lines.append(f"{price_lead} before applicable tax. "
                                     f"If you choose a {_money(requested_credit)} prepaid AI-credit pack, which costs {_money(credit_price)}, that makes "
                                     f"{_money(monthly + credit_price)} for those two items before any applicable tax "
                                     "and without optional setup assistance. This is an example, not a checkout quote.")
        if fit_note:
            lines.append(fit_note)
    if channel:
        if re.search(
            r'\b(?:can|could|how\s+can)\s+(?:i|we)\s+(?:buy|purchase)\s+'
            r'(?:ai\s+)?(?:phone\b|whats\s*app\b)', question, re.I,
        ):
            lines.append('You can apply today at no charge; you can only pay for a plan after approval.')
        lines.append(knowledge['channel_availability'])
    if credit or first:
            lines.append('Each paid month includes AI credit for the plan. Extra prepaid packs in AI Budget are '
                     + _pack_prices(packs)
                     + ' before applicable tax. You receive the credit amount and pay that listed pack price. '
                     'Each listed price is higher than the credit received because it is the complete charge for that pack, '
                     'including the cost of taking the payment. Every customer pays the same price whichever card they use, '
                     'and nothing extra is added at checkout. Packs are available as one-off top-ups or a monthly scheduled '
                     'AI credit payment that adds the same credit each month and can be changed or cancelled anytime. '
                     'How long the credit lasts depends on model and token usage.')
    if first or setup:
        lines.append(f"Optional one-time guided setup costs {_money(priced_plan['setup_pence'])} before applicable tax "
                     "or an accepted discount; it isn’t required and doesn’t include installation. "
                     "Your team or web developer installs the widget.")
        from service.platform_promotions import public_flags
        if not public_flags()['assistance_enabled']:
            lines.append('New guided setup purchases are currently paused.')
        elif first and setup and priced_plan['purchasable'] and not re.search(
            r'\b(?:no|without)\s+(?:(?:optional|guided)\s+)*setup\b', question, re.I,
        ):
            lines.append(f'If you also choose guided setup, the total is '
                         f'{_money(monthly + credit_price + priced_plan["setup_pence"])} before any applicable '
                         'tax or an accepted discount.')
    existing_customer = bool(re.search(r'\b(?:already\s+approved|existing\s+account|my\s+subscription|switch\s+plan)\b', question, re.I))
    if first and priced_plan['purchasable']:
        dest_id = ('platform_plan_' + priced_plan['id']) if existing_customer else 'platform_apply'
    elif credit and not channel and not first and not setup:
        dest_id = 'platform_credit_terms'
    else:
        dest_id = 'platform_plans'
    return _finalize_buyer_reply('\n\n'.join(lines), dest_id, question)


def automatic_buyer_answer(question: str, knowledge: dict | None, history=None) -> str | None:
    """Use public tariff facts, not saved FAQ text or an estimated model quote."""
    result = automatic_buyer_response(question, knowledge, history)
    return result[0] if result else None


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
    if _wants_brief(question):
        summary = '; '.join(f"{plan['name']} is {_money(plan['monthly_pence'])}/month ({plan['channel_summary'].lower()})"
                            for plan in selected)
        return summary + ', with included monthly AI credit and a 14-day trial that includes £1 of free AI credit.'
    lines = [f"{plan['name']}: £{plan['monthly_pence']/100:.2f}/month, billed monthly, "
             f"plus £{plan['setup_pence']/100:.2f} optional one-time assistance; "
             f"{plan['channel_summary']}; {plan['locations']} {'location' if plan['locations'] == 1 else 'locations'}, "
             f"{plan['staff_accounts']} {'staff account' if plan['staff_accounts'] == 1 else 'staff accounts'}."
             + (' Coming soon.' if not plan['purchasable'] else '')
             for plan in selected]
    from service.plan_catalog import vat_percent
    tax = f' VAT is charged at {vat_percent()}%.' if vat_percent() else ''
    if not tax and re.search(r'\b(?:vat|tax|taxes)\b', question, re.I):
        tax = ' No VAT is added to the published prices.'
    lines.append('Each paid month includes AI credit: £10 on Starter and Business, £20 on Scale. Unused included credit does not roll over. '
                 'A 14-day trial includes £1 of free AI credit. There is no fixed message allowance. '
                 'Usage depends on the selected model and tokens. Paid AI pauses when credit cannot cover the next request; there are no automatic overage charges. Optional £5 automatic recharge requires explicit authorisation, a monthly purchase cap and platform availability.' + tax)
    from service.platform_promotions import public_flags
    if not public_flags()['assistance_enabled']:
        lines.append('New setup assistance checkouts are temporarily paused. You can still subscribe and set up V7 yourself.')
    lines.append('One-time assistance is an optional add-on and is not needed to activate. The workspace includes owner install guides for common website builders.')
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


_STALE_PLATFORM_CLAIMS = re.compile(
    r'(?:whatsapp\s+is\s+planned\s+for\s+scale|'
    r'scale(?:,\s+which)?\s+is\s+(?:coming\s+soon|closed|not\s+open)|'
    r'phone\s+(?:calling\s+|answering\s+)?(?:isn[\'’]t|is\s+not)\s+offered\s+on\s+any\s+public\s+plan|'
    r'use\s+the\s+email\s+link|email\s+link\s+will\s+open|'
    r'£5\s+or\s+£20\s+(?:credit\s+)?packs?)',
    re.I,
)

# One description of staff takeover, so every answer states the same plans and limits.
_TAKEOVER_DETAIL = (
    'you or staff you choose take over from the V7 console and reply in the same chat. The AI stays silent until you '
    'hand it back, or for 30 minutes after your last reply. WhatsApp only allows replies within 24 hours of the '
    'customer’s last message.'
)
_TAKEOVER_CLAIM = re.compile(
    r'(?:receptionist|staff|employee|team\s+member|agent)\s+can\s+(?:join|jump\s+in(?:to)?|step\s+in(?:to)?|take\s*over)\s+'
    r'(?:the\s+|a\s+)?(?:same\s+|live\s+)?(?:chat|conversation)',
    re.I,
)
# Saved text from before staff takeover existed.
_RETIRED_TAKEOVER_DENIAL = re.compile(
    r'(?:does\s+not|doesn[\'’]t|do\s+not|don[\'’]t|cannot|can[\'’]t)\s+(?:currently\s+)?(?:offer|support|provide|include|have)\s+'
    r'(?:a\s+|any\s+)?(?:live\s+(?:chat\s+)?|staff\s+|human\s+)takeover',
    re.I,
)


def _wrong_takeover(text: str) -> bool:
    """True for a denial not about Starter, or a promise that does not say which plans include it."""
    if _RETIRED_TAKEOVER_DENIAL.search(text) and not re.search(r'\bStarter\b', text):
        return True
    return bool(_TAKEOVER_CLAIM.search(text)) and not re.search(r'\b(?:Business|Scale)\b', text)


def sanitize_platform_knowledge(
    tenant: str,
    knowledge: dict[str, Any],
    playbook: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Strip retired/contradictory platform FAQs and stale handoff text for Vertex Seven."""
    clean_playbook = dict(playbook) if isinstance(playbook, dict) else {}
    if not tenant or not subscriptions.internal_business(tenant):
        return knowledge, clean_playbook

    if isinstance(clean_playbook.get('handoff_message'), str) and _STALE_PLATFORM_CLAIMS.search(clean_playbook['handoff_message']):
        clean_playbook['handoff_message'] = (
            'You can reach the Vertex Seven team using the Contact Vertex Seven button (/contact), '
            'or email info@vertex-seven.com (and support@vertex-seven.com for billing or account help).'
        )

    def _has_stale(value: Any) -> bool:
        if isinstance(value, str):
            return bool(_STALE_PLATFORM_CLAIMS.search(value) or _wrong_takeover(value))
        if isinstance(value, dict):
            return any(_has_stale(v) for v in value.values())
        if isinstance(value, list):
            return any(_has_stale(v) for v in value)
        return False

    cleaned: dict[str, Any] = {}
    for key, value in knowledge.items():
        if key.startswith(('faq:', 'matched_faq:', 'website:', 'page:')) and _has_stale(value):
            continue
        cleaned[key] = value
    return cleaned, clean_playbook


def _find_destination_action(destinations: list[dict[str, Any]], dest_id: str, url_suffix: str) -> dict[str, str] | None:
    for row in destinations or []:
        if not isinstance(row, dict):
            continue
        url = str(row.get('url') or '')
        if row.get('id') == dest_id or (url_suffix and url.endswith(url_suffix)):
            label = str(row.get('label') or '').strip()
            if label and url:
                return {'type': 'navigate', 'label': label, 'url': url}
    return None


def enforce_platform_reply(
    tenant: str,
    question: str,
    reply: str,
    actions: list[dict[str, Any]],
    history: Any,
    destinations: list[dict[str, Any]],
) -> tuple[str, list[dict[str, Any]]]:
    """Post-generation consistency guardrail for grounded LLM replies on Vertex Seven."""
    if not tenant or not subscriptions.internal_business(tenant) or not isinstance(reply, str) or not reply.strip():
        return reply, actions

    from service.ai_budget import customer_pack_options
    plans = public_plans()
    from service.buyer_scope import short_buyer_answer
    scoped = short_buyer_answer(question, plans, _recent_buyer_questions(history), _money)
    if scoped:
        answer, target = scoped
        matched = [dict(type='navigate', label=row['label'], url=row['url']) for row in destinations
                   if row.get('enabled', True) and row.get('id') == target][:1]
        if target == 'platform_apply':
            from service.business_applications import settings
            if not settings(public=True)['intake_enabled']:
                return 'Applications are closed right now. Please contact the team about availability.', []
            if not matched:
                answer += ' Ask the team for the application page.'
        return answer, matched
    packs = customer_pack_options()
    profile = _extract_buyer_profile(question, history)
    out_reply = reply
    out_actions = list(actions or [])

    # 1) Staff takeover depends on the plan: correct a denial, or a promise that names no plan.
    if _wrong_takeover(out_reply):
        out_reply = (
            'On Business and Scale, your staff can take over a website or WhatsApp chat: ' + _TAKEOVER_DETAIL + '\n\n'
            'Starter does not include this. There, V7 shares your team’s contact details or captures a quote or '
            'callback request in your workspace so your staff can follow up by email or phone.'
        )
        contact_act = _find_destination_action(destinations, 'platform_contact', '/contact')
        return out_reply, ([contact_act] if contact_act else [])

    if _STALE_PLATFORM_CLAIMS.search(out_reply):
        if re.search(r'\b(?:email\s+link)\b', out_reply, re.I):
            out_reply = re.sub(
                r'[^.\n]*\bemail\s+link\b[^.\n]*\.?',
                'Use the Contact Vertex Seven button below or email info@vertex-seven.com.',
                out_reply,
                flags=re.I,
            ).strip()
        else:
            open_plans = [p for p in plans if p.get('purchasable', True)]
            plan_list = ', '.join(f"{p['name']} ({_money(p['monthly_pence'])}/month)" for p in open_plans)
            out_reply = (
                _public_channel_summary(plans)
                + f'\n\nOpen plans: {plan_list}. '
                'Apply first with no payment taken, then choose your plan after approval.'
            )
            apply_act = _find_destination_action(destinations, 'platform_apply', '/console/?apply=1')
            return out_reply, ([apply_act] if apply_act else out_actions)

    # 2) Catch mathematically under-sized plan recommendations (e.g. Starter for 8 staff!).
    rec_starter = bool(re.search(
        r'\b(?:recommend\w*\s+starter|starter\s+(?:\([^)]+\)\s+)?is\s+(?:the\s+)?(?:right|best)\s+fit|'
        r'go\s+with\s+starter|choose\s+starter|start\s+with\s+starter)\b',
        out_reply,
        re.I,
    ))
    rec_business = bool(re.search(
        r'\b(?:recommend\w*\s+business|business\s+(?:\([^)]+\)\s+)?is\s+(?:the\s+)?(?:right|best)\s+fit|'
        r'go\s+with\s+business|choose\s+business)\b',
        out_reply,
        re.I,
    ))
    rec_scale = bool(re.search(
        r'\b(?:recommend\w*\s+scale|scale\s+(?:\([^)]+\)\s+)?is\s+(?:the\s+)?(?:right|best)\s+fit|'
        r'go\s+with\s+scale|choose\s+scale)\b',
        out_reply,
        re.I,
    ))
    under_sized = (
        (rec_starter and (profile.staff_count > 2 or profile.location_count > 1 or profile.wants_whatsapp or profile.wants_email or profile.wants_phone))
        or (rec_business and (profile.staff_count > 5 or profile.location_count > 5 or profile.wants_phone))
        or ((rec_starter or rec_business or rec_scale) and (profile.staff_count > 15 or profile.location_count > 15))
    )
    if under_sized:
        _, fixed_reply, dest_id = _evaluate_plan_fit(profile, plans, packs)
        if profile.credit_budget_pence is not None and profile.credit_budget_pence < packs[0]['credit_pence']:
            fixed_reply += '\n\n' + _credit_budget_reply(profile.credit_budget_pence, packs)
        dest_suffix = {
            'platform_apply': '/console/?apply=1',
            'platform_contact': '/contact',
            'platform_plan_starter': '/console/subscription?plan=starter',
            'platform_plan_business': '/console/subscription?plan=business',
            'platform_plan_scale': '/console/subscription?plan=scale',
        }.get(dest_id, '')
        act = _find_destination_action(destinations, dest_id, dest_suffix)
        return fixed_reply, ([act] if act else out_actions)

    # A previous budget constrains purchases, not unrelated support questions.
    credit_purchase = (
        re.search(r'\b(?:credits?|top[ -]?ups?|prepaid|ai budget|spending cap|ai spend(?:ing)?|ai usage)\b', question, re.I)
        and re.search(r'\b(?:buy|purchase|afford|packs?|costs?|price|limit|budget|spend|cap|within|under|maximum)\b', question, re.I)
    )
    if credit_purchase and profile.credit_budget_pence is not None and profile.credit_budget_pence < packs[0]['credit_pence']:
        acknowledged = bool(re.search(
            r'\b(?:cannot\s+buy|can[\'’]t\s+buy|not\s+enough|won[\'’]t\s+cover|does\s+not\s+cover|no\s+[—\-]\s+you\s+cannot|'
            r'below\s+the\s+(?:smallest|minimum)|under\s+the\s+(?:smallest|minimum))\b',
            out_reply,
            re.I,
        ))
        if not acknowledged:
            fixed_reply = _credit_budget_reply(profile.credit_budget_pence, packs)
            act = _find_destination_action(destinations, 'platform_credit_terms', '/ai-usage-pricing')
            return fixed_reply, ([act] if act else out_actions)

    # 4) Guarantee clickable Contact button when reply directs user to Vertex Seven email/team.
    mentions_contact = bool(re.search(r'info@vertex-seven\.com|support@vertex-seven\.com|\bcontact\s+(?:vertex\s*seven|our\s+team|us)\b', out_reply, re.I))
    has_contact_action = any(str(a.get('url') or '').endswith('/contact') for a in out_actions if isinstance(a, dict))
    if mentions_contact and not has_contact_action:
        contact_act = _find_destination_action(destinations, 'platform_contact', '/contact')
        if contact_act:
            out_actions.insert(0, contact_act)

    # 5) Replace sign-in-walled /console/subscription?plan=... buttons with Apply for V7 for new buyers.
    if not profile.existing_customer:
        apply_act = _find_destination_action(destinations, 'platform_apply', '/console/?apply=1')
        if apply_act:
            rewritten: list[dict[str, Any]] = []
            added_apply = False
            for act in out_actions:
                url = str(act.get('url') or '') if isinstance(act, dict) else ''
                if '/console/subscription?plan=' in url:
                    if not added_apply:
                        rewritten.append(apply_act)
                        added_apply = True
                else:
                    rewritten.append(act)
            out_actions = rewritten

    return out_reply, out_actions[:3]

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
        {'id':'platform_apply','label':'Apply for V7','url':origin+'/console/?apply=1',
         'purpose':'Submit your business details for approval; no payment is taken when applying.'},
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
        'plan_fit': 'Starter fits small website-only businesses with one location and up to two staff accounts plus the owner. Business adds email and WhatsApp plus more locations and staff. Scale adds experimental phone calling and higher limits.',
        'application_vs_payment': 'All three plans are open. Applying submits your business details for approval with no payment taken; after approval you choose a plan and pay in Subscription.',
        'handoff_capability': 'V7 does not offer live chat takeover where staff join the same chat window. It shares team contact details or captures a quote or callback request in your workspace for your team to follow up.',
        'quote_capture': 'Once quote requests are enabled in your workspace, website chat checks saved services and coverage areas, collects the customer name, contact details and job details in the built-in quote form, and saves the request to Sales & Customers for team follow-up. Nothing is booked or charged automatically.',
        'keeping_number': 'Businesses keep and bring their own business phone number (or rent one from a provider) for WhatsApp via Meta or Twilio, and for experimental phone calling on Scale via call forwarding or Twilio/Meta; number rental and provider charges are separate.',
        'no_credit_behavior': 'When prepaid AI credit cannot cover the next paid reply, paid AI pauses automatically with no automatic overage charges; saved business knowledge stays available and the workspace administrator is alerted.',
        'spending_control': 'Leave automatic recharge off (it is off by default), top up only the prepaid pack you want, pick a lower-cost model in AI Budget and keep instructions concise. Paid AI stops when balance runs out with no automatic overage.',
        'website_updates': 'A public website import does not update automatically when your site changes; trigger a manual refresh in your workspace or update prices directly in Catalogue / Services. Scheduled automatic sync is only for supported store or feed connections under Data Sources & Sync.',
        'fixing_answers': 'Fix a wrong price or answer yourself in your workspace: update the saved price in Catalogue / Services, remove or update older conflicting text in FAQs or imported pages, and retest in Test your assistant.',
        'cancellation_and_unused_credit': 'Cancel renewal anytime in Subscription via Stripe controls; your plan and chat widget keep working until the end of the current paid billing period unless suspended earlier for a policy breach or disputed charge. Unused prepaid AI credit carries forward while active, is non-transferable and is not refunded at discretion on cancellation (statutory rights and billing-error corrections remain unaffected).',
        'free_demo': 'There is no free plan or free trial workspace, but visitors can try the live V7 assistant on the homepage for free and applying takes no payment until approved.',
        'implementation_support': setup_support(),
        'vat_percent': vat_percent(),
    }


_BRIEF_REQUEST = re.compile(
    r'\b(?:in (?:one|a single|1) sentence|one sentence|single sentence|1 sentence|'
    r'briefly|short answer|keep it (?:short|brief)|one[- ]liner|tl;?dr)\b',
    re.I,
)


def _wants_brief(question: str) -> bool:
    return bool(_BRIEF_REQUEST.search(question))


def _first_sentence(text: str) -> str:
    """Return the first complete sentence without splitting on decimals like £99.00."""
    first_para = text.strip().split('\n\n', 1)[0].strip()
    match = re.search(r'(?<!\d)[.!?](?:\s|$)', first_para)
    if not match:
        return first_para
    return first_para[:match.start() + 1].strip()


_NUMBER_WORDS: dict[str, int] = {
    'one': 1, 'a': 1, 'single': 1, 'two': 2, 'couple': 2, 'three': 3, 'four': 4, 'five': 5,
    'six': 6, 'seven': 7, 'eight': 8, 'nine': 9, 'ten': 10, 'eleven': 11, 'twelve': 12,
    'dozen': 12, 'thirteen': 13, 'fourteen': 14, 'fifteen': 15, 'sixteen': 16, 'seventeen': 17,
    'eighteen': 18, 'nineteen': 19, 'twenty': 20, 'thirty': 30, 'forty': 40, 'fifty': 50,
}


def _extract_count(text: str, noun_pattern: str) -> int:
    """Extract the largest numeric or spelled-out count preceding a given noun."""
    word_alt = '|'.join(sorted(_NUMBER_WORDS, key=len, reverse=True))
    pattern = re.compile(
        rf'\b(\d+|{word_alt})(?:[- ]+(?:person|member|strong))?\s+(?:other\s+|active\s+|additional\s+|extra\s+)?(?:{noun_pattern})\b',
        re.I,
    )
    found = [0]
    for raw in pattern.findall(text):
        token = raw.lower()
        if token.isdigit():
            found.append(int(token))
        elif token in _NUMBER_WORDS:
            found.append(_NUMBER_WORDS[token])
    hyphen_pattern = re.compile(rf'\b(\d+|{word_alt})[- ]+(?:person|staff|employee|branch|location)\b', re.I)
    if 'staff' in noun_pattern or 'person' in noun_pattern:
        for raw in hyphen_pattern.findall(text):
            token = raw.lower()
            if token.isdigit():
                found.append(int(token))
            elif token in _NUMBER_WORDS:
                found.append(_NUMBER_WORDS[token])
    return max(found)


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
            'AI credit is separate. Existing assistance payments are not refunded and discounts do not stack. '
            'Sign in to Account & security or Subscription to share or accept a referral.')


def automatic_buyer_response(question: str, knowledge: dict | None, history=None) -> tuple[str, str] | None:
    """Return (reply, destination_id) from authoritative live V7 platform terms."""
    if not knowledge or re.search(r'\b(?:referr?al|refer|discount\w*|coupon\w*|promo(?:tion)?\w*|codes?)\b',
                                  question, re.I):
        return None

    from service.ai_budget import customer_pack_options
    plans = public_plans()
    packs = customer_pack_options()
    prior = ' '.join(row['content'] for row in (history or [])[-4:] if isinstance(row, dict)
                     and row.get('role') == 'user' and isinstance(row.get('content'), str))

    def named_plan(name: str):
        return next((plan for plan in plans if plan['name'].lower() == name.lower()), None)

    # "I run a small business" describes the buyer, not a request for Business.
    def explicit_plan(text: str):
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
    quote_capture_q = bool(
        not quote_example_q
        and (
            re.search(
                r'\b(?:quote\s+(?:request|enquiry|inquiry|form)|collect\s+(?:a\s+)?(?:\w+\s+)?(?:quote|callback)|'
                r'capture\s+(?:a\s+)?(?:\w+\s+)?(?:quote|callback)|take\s+(?:a\s+)?(?:\w+\s+){0,2}(?:quote|callback)|'
                r'boiler\s+quote|job\s+quote|estimate\s+(?:request|enquiry)|'
                r'(?:can|could|does|will)\s+(?:it|v7|the\s+(?:chat|widget|bot|assistant))\s+(?:also\s+)?(?:take|collect|capture|handle|pass|queue)\s+'
                r'(?:a\s+)?(?:\w+\s+){0,3}(?:quote|callback|enquiry))\b',
                question,
                re.I,
            )
            and not re.search(r'\b(?:checkout\s+quote)\b', question, re.I)
        )
    )
    if live_takeover and quote_capture_q:
        reply = (
            'Yes — once you turn on quote or callback requests in your workspace, the chat can collect a boiler quote '
            'or callback enquiry (name, contact details and job description) and save it in Sales & Customers so your '
            'team can follow up; nothing is booked or charged automatically.\n\n'
            'No — V7 does not offer live chat takeover where a receptionist or staff member joins the same chat '
            'window. Instead, your team follows up from the saved request by phone or email.'
        )
        return _finalize_buyer_reply(reply, 'platform_quote_example', question)
    if live_takeover:
        reply = (
            'No — V7 does not offer live chat takeover where your staff or receptionist join the same chat window.\n\n'
            'Instead, when a visitor asks for a person, V7 shares your team’s contact details or captures a quote or '
            'callback request in your workspace so your staff can follow up by email or phone.'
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
            'You can cancel renewal anytime in Subscription (using the Stripe billing controls), and your plan and '
            'chat widget keep working until the end of your current paid billing period unless suspended earlier '
            'for a policy breach or a disputed charge.\n\n'
            'Unused prepaid AI credit carries forward while your account is active, is non-transferable, and is not '
            'refunded at our discretion on cancellation, suspension or termination. Statutory rights and corrections '
            'of duplicate, erroneous or unauthorised charges remain unaffected — email support@vertex-seven.com for '
            'billing or credit questions.'
        )
        return _finalize_buyer_reply(reply, 'platform_credit_terms', question)

    # 3) Quote-form example request (distinguish from general quote capture).
    if quote_example_q:
        reply = (
            'There isn’t an interactive quote form you can submit in this public Vertex Seven demo, because it is set '
            'up to answer questions about V7 itself.\n\n'
            'You can see how a plumber boiler quote works in our homepage walkthrough (“From a question to a quote '
            'request”) — note that it is an illustrated 3-step walkthrough rather than a live form.'
        )
        return _finalize_buyer_reply(reply, 'platform_quote_example', question)

    # 4) Quote / callback enquiry capture capability (e.g. boiler quote for a plumber).
    if quote_capture_q:
        reply = (
            'Yes — once you turn on quote or callback requests in your workspace, the chat can collect a quote enquiry '
            'for a callback directly from website visitors.\n\n'
            'It checks your saved services and coverage areas, collects the customer’s name, contact details and job '
            'description (such as boiler details or postcode) in the built-in chat form, and saves the enquiry under '
            'Sales & Customers in your workspace so your team can call or email them back to follow up. Nothing is '
            'booked, confirmed or charged automatically.'
        )
        return _finalize_buyer_reply(reply, 'platform_quote_example', question)

    # 5) Fixing a wrong price or bad AI answer yourself.
    fix_answer_q = bool(
        re.search(r'\b(?:wrong\s+price|quoted\s+the\s+wrong|incorrect\s+price|bad\s+answer|wrong\s+answer|'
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
        return _finalize_buyer_reply(reply, 'platform_contact', question)

    # 6) Automatic website updates / keeping prices current.
    website_sync_q = bool(
        re.search(r'\b(?:pick\s+up\s+(?:website|site|price)\s+changes|update\w*\s+automatically|'
                  r'automatically\s+(?:update|sync|refresh|pick\s+up)|keep\s+(?:my\s+)?prices?\s+(?:current|up\s+to\s+date)|'
                  r'if\s+i\s+change\s+(?:my\s+)?(?:website|prices?))\b', question, re.I)
    )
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
            'You’ll need whoever manages your website (or a web developer) to paste one short chat script from your '
            'V7 workspace into your site.\n\n'
            'Your workspace provides copy-ready instructions you can forward to them; Vertex Seven does not log into '
            'WordPress or install the chat for you.'
        )
        return _finalize_buyer_reply(reply, 'platform_apply', question)

    # 8) Talking to someone / contacting Vertex Seven (always returns clickable Contact button).
    contact_v7_q = bool(
        re.search(r'\b(?:how\s+(?:do|can)\s+i\s+(?:talk|speak|contact|reach|email)\s+(?:to\s+|with\s+)?(?:someone|a\s+human|a\s+person|your\s+team|vertex\s*seven|v7|you)|'
                  r'(?:talk|speak)\s+to\s+(?:someone|a\s+human|a\s+person|your\s+team|sales)|'
                  r'contact\s+(?:vertex\s*seven|your\s+team|sales|support))\b', question, re.I)
        and not re.search(r'\b(?:live\s+takeover|receptionist|my\s+staff|my\s+team)\b', question, re.I)
    )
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
            'There is no free plan or free trial workspace, but you can try the live V7 assistant on our homepage '
            'for free right now.\n\n'
            'When you are ready for your own business workspace, applying is free and no payment is taken until your '
            'business is approved and you choose a plan.'
        )
        return _finalize_buyer_reply(reply, 'platform_demo', question)

    # 10) Scale open / applying vs paying clarity.
    apply_or_scale_open_q = bool(
        (re.search(r'\bscale\b', question, re.I)
         and re.search(r'\b(?:open|closed|available|coming\s+soon|waitlist|apply|buy)\b', question, re.I)
         and not re.search(r'\b(?:first\s+month|how\s+much|cost|price)\b', question, re.I))
        or re.search(r'\b(?:does\s+applying\s+(?:take|charge)\s+payment|pay\s+when\s+(?:i\s+)?apply|'
                     r'apply(?:ing)?\s+vs\.?\s+buy(?:ing)?|how\s+does\s+applying\s+work)\b', question, re.I)
    )
    if apply_or_scale_open_q:
        reply = (
            'All three plans — Starter (£99/month), Business (£199/month) and Scale (£349/month) — are open, and '
            'applying takes no payment.\n\n'
            'Submitting an application sends your business details for approval first; once approved, you sign in, '
            'choose your plan, and complete checkout in Subscription.'
        )
        return _finalize_buyer_reply(reply, 'platform_apply', question)

    # 11) What works without AI credit / when credit runs out.
    no_credit_q = bool(
        re.search(r'\b(?:without\s+(?:ai\s+)?credit|no\s+(?:ai\s+)?credit|run\s+out\s+of\s+(?:ai\s+)?credit|'
                  r'runs?\s+out\s+of\s+(?:ai\s+)?credit|when\s+(?:my\s+|the\s+)?(?:ai\s+)?credit\s+(?:runs?\s+out|hits?\s+(?:0|£0|zero)|is\s+(?:0|£0|zero|empty))|'
                  r'credit\s+is\s+(?:0|£0|zero|empty)|zero\s+credit)\b', question, re.I)
    )
    if no_credit_q:
        reply = (
            'When prepaid AI credit cannot cover the next paid reply, paid AI replies pause automatically with '
            'no automatic overage charges.\n\n'
            'Your assistant can still use saved business knowledge (such as FAQs, contact details and saved business '
            'information), and your workspace administrator receives a usage alert so you can top up manually '
            'whenever you choose.'
        )
        return _finalize_buyer_reply(reply, 'platform_credit_terms', question)

    # 12) Spending control / AI credit hard-budget check (e.g. "£5 hard limit for AI credit" or "stay within £10 for 50 enquiries").
    spending_amounts = re.findall(r'(?:£|\bGBP\s*)(\d+(?:\.\d{1,2})?)(?![\d.])', question, re.I)
    credit_budget_limit_q = bool(
        spending_amounts
        and re.search(r'\b(?:ai\s+(?:credit|budget|spend|spending|usage)|prepaid\s+credit|credit\s+(?:pack|budget|limit))\b', question, re.I)
        and re.search(r'\b(?:hard\s+limit|limit|max(?:imum)?|budget|cap|only\s+(?:have|spend|want\s+to\s+spend)|'
                      r'can[\'’]?t\s+(?:spend|go)\s+(?:over|above|more)|under|within|enough|buy)\b', question, re.I)
        and not re.search(r'\b(?:starter|business\s+plan|scale|first\s+month|subscription)\b', question, re.I)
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
        min_pack_pence = packs[0]['credit_pence']
        min_pack_str = _money(min_pack_pence)
        pack_list = ', '.join(_money(p['credit_pence']) for p in packs[:-1]) + ' and ' + _money(packs[-1]['credit_pence'])
        if spending_amounts:
            cap_val = Decimal(spending_amounts[0])
            cap_pence = int((cap_val * 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
            cap_label = _money(cap_pence)
            if cap_pence < min_pack_pence:
                reply = (
                    f'No — you cannot buy a prepaid AI credit pack within a {cap_label} limit.\n\n'
                    f'The smallest prepaid AI credit pack is {min_pack_str} before applicable tax (available packs are '
                    f'{pack_list}). Optional £5 automatic recharge only tops up an existing active workspace after you '
                    'explicitly authorise a saved card — it cannot be purchased as a standalone starting pack.'
                )
                return _finalize_buyer_reply(reply, 'platform_credit_terms', question)
        else:
            cap_label = min_pack_str
        reply = (
            f'To stay within a {cap_label} AI budget, load a single prepaid credit pack (starting from {min_pack_str}) '
            'and leave automatic recharge turned off — it is off by default.\n\n'
            'Paid AI replies pause automatically when your balance runs out, with no automatic overage charges. To '
            'stretch your credit across more enquiries, choose a lower-cost model in AI Budget and keep instructions '
            'concise; actual usage depends on model rates and reply length.'
        )
        return _finalize_buyer_reply(reply, 'platform_credit_terms', question)

    # 13) Direct yes/no affordability check (e.g. "Does £100 cover Starter with paid AI replies?").
    affordability_amounts = re.findall(r'(?:£|\bGBP\s*)(\d+(?:\.\d{1,2})?)(?![\d.])', question, re.I)
    affordability_q = bool(
        affordability_amounts
        and re.search(r'\b(?:cover|enough\s+for|afford|sufficient\s+for|get\s+started\s+with)\b', question, re.I)
        and re.search(r'\b(?:starter|business\s+plan|scale|paid\s+ai|ai\s+(?:replies|credit)|plan|month)\b', question, re.I)
    )
    if affordability_q:
        plan = explicit_plan(question) or explicit_plan(prior) or plans[0]
        budget = Decimal(affordability_amounts[0])
        budget_pence = int((budget * 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
        min_pack = packs[0]['credit_pence']
        min_total = plan['monthly_pence'] + min_pack
        existing_customer = bool(re.search(r'\b(?:already\s+approved|existing\s+account|my\s+subscription|switch\s+plan)\b', question, re.I))
        dest_id = ('platform_plan_' + plan['id']) if (existing_customer and plan['purchasable']) else 'platform_apply'
        if budget_pence < min_total:
            reply = (
                f'No — {_money(budget_pence)} does not cover {plan["name"]} with paid AI replies.\n\n'
                f'{plan["name"]} is {_money(plan["monthly_pence"])}/month and the smallest prepaid AI credit pack is '
                f'{_money(min_pack)}, making {_money(min_total)} for those two items before any applicable tax '
                f'(without optional {_money(plan["setup_pence"])} setup assistance). This is an example, not a checkout quote.'
            )
        else:
            reply = (
                f'Yes — {_money(budget_pence)} covers {plan["name"]} ({_money(plan["monthly_pence"])}/month) plus the '
                f'smallest {_money(min_pack)} prepaid AI credit pack ({_money(min_total)} before any applicable tax, '
                f'without optional {_money(plan["setup_pence"])} setup assistance). This is an example, not a checkout quote.'
            )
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
    recommend_q = bool(
        not channel_lookup_q
        and re.search(
            r'\b(?:which\s+plan|what\s+plan|recommend\w*|best\s+plan|right\s+plan|right\s+fit|'
            r'plan\s+(?:do\s+i\s+need|should\s+i\s+(?:pick|choose|get|buy)|fits?)|'
            r'help\s+me\s+(?:choose|pick)\s+(?:a\s+)?plan)\b',
            question,
            re.I,
        )
    )
    if recommend_q and not re.search(r'\b(?:first\s+month|upfront|initial\s+(?:payment|cost))\b', question, re.I):
        combined_context = f'{prior} {question}'.strip()
        wants_phone = bool(re.search(r'\b(?:phone\s+(?:call\w*|answer\w*|handl\w*|receptionist)|voice\s+call\w*|inbound\s+call\w*)\b', combined_context, re.I))
        wants_wa_or_email = bool(re.search(r'\b(?:whats\s*app|email\s+(?:channel|repl\w*|support|enquir\w*))\b', combined_context, re.I))
        website_only = bool(re.search(r'\b(?:only\s+(?:want|need)\s+website|just\s+website|website[- ]only|website\s+enquir\w*|website\s+chat\s+only)\b', question, re.I))
        staff_nouns = r'staff(?:\s+accounts?)?|employees?|people|person|team\s+members?|users?|advisors?|receptionists?'
        loc_nouns = r'locations?|branches?|sites?|offices?|shops?|stores?'
        max_staff = max(_extract_count(question, staff_nouns), _extract_count(prior, staff_nouns))
        max_locations = max(_extract_count(question, loc_nouns), _extract_count(prior, loc_nouns))
        existing_customer = bool(re.search(r'\b(?:already\s+approved|existing\s+account|my\s+subscription|switch\s+plan)\b', question, re.I))

        if max_staff > 15 or max_locations > 15:
            reply = (
                'None of our three standard public plans covers more than 15 staff accounts or 15 locations.\n\n'
                'Scale (£349/month before applicable tax) is our largest public plan with up to 15 locations and 15 '
                'staff accounts plus the business owner. Contact the Vertex Seven team so we can discuss your setup.'
            )
            return _finalize_buyer_reply(reply, 'platform_contact', question)

        if max_staff > 5 or max_locations > 5 or (wants_phone and not website_only):
            scale = named_plan('Scale') or plans[-1]
            if max_staff > 5:
                lead = (
                    f'Scale ({_money(scale["monthly_pence"])}/month before applicable tax) is the right fit for '
                    f'{max_staff} staff — Starter only supports 2 staff accounts and Business supports 5, while Scale '
                    'covers up to 15 staff accounts plus the business owner.'
                )
            elif max_locations > 5:
                lead = (
                    f'Scale ({_money(scale["monthly_pence"])}/month before applicable tax) is the right fit for '
                    f'{max_locations} locations — Starter covers 1 location and Business covers 5, while Scale covers '
                    'up to 15 locations.'
                )
            else:
                lead = (
                    f'Scale ({_money(scale["monthly_pence"])}/month before applicable tax) is the right fit if you '
                    'want experimental phone calling alongside website chat, email and WhatsApp.'
                )
            reply = (
                f'{lead}\n\n'
                'Scale includes website chat, email, WhatsApp and experimental phone calling, up to 15 locations and '
                '15 staff accounts plus the business owner. AI credit is separately prepaid (packs from £10), and '
                'WhatsApp/phone require your own business number and provider setup (Meta or Twilio; separate charges). '
                'Apply first with no payment taken — you choose your plan after approval.'
            )
            if keep_number_q:
                reply += '\n\nYes — you keep and bring your own business phone number (or rent one from a provider).'
            return _finalize_buyer_reply(reply, 'platform_plan_scale' if existing_customer else 'platform_apply', question)

        if max_staff > 2 or max_locations > 1 or (wants_wa_or_email and not website_only):
            business = named_plan('Business') or plans[1]
            if max_staff > 2:
                lead = (
                    f'Business ({_money(business["monthly_pence"])}/month before applicable tax) is the right fit for '
                    f'{max_staff} staff — Starter is limited to 2 staff accounts, while Business covers up to 5 staff '
                    'accounts plus the business owner.'
                )
            elif max_locations > 1:
                lead = (
                    f'Business ({_money(business["monthly_pence"])}/month before applicable tax) is the right fit for '
                    f'{max_locations} locations — Starter is limited to 1 location, while Business covers up to 5 locations.'
                )
            else:
                lead = (
                    f'Business ({_money(business["monthly_pence"])}/month before applicable tax) is the right fit if '
                    'you need WhatsApp or email support, or up to 5 locations and 5 staff accounts plus the business owner.'
                )
            reply = (
                f'{lead}\n\n'
                'AI credit is separately prepaid (packs from £10), and WhatsApp requires your own business number and '
                'Meta/Twilio provider setup (provider charges are separate). Apply first with no payment taken — you '
                'choose your plan after approval.'
            )
            if keep_number_q:
                reply += '\n\nYes — you keep and bring your own business phone number (or rent one from a provider).'
            return _finalize_buyer_reply(reply, 'platform_plan_business' if existing_customer else 'platform_apply', question)

        starter = named_plan('Starter') or plans[0]
        reply = (
            f'Starter ({_money(starter["monthly_pence"])}/month before applicable tax) is the right fit for a small '
            'business that only needs website chat enquiries.\n\n'
            'It covers website chat, 1 location, and up to 2 staff accounts plus the business owner — you do not need '
            '£199/month Business unless you want email/WhatsApp or more staff and locations. Prepaid AI credit is '
            'separate (smallest pack £10, making £109/month example first-month spend before applicable tax without '
            'optional £100 setup assistance). Apply first with no payment taken — you choose your plan after approval.'
        )
        if keep_number_q:
            reply += ('\n\nYes — if you later add WhatsApp on Business or experimental phone calling on Scale, you '
                      'keep and bring your own business phone number (number rental and Meta/Twilio charges are separate).')
        return _finalize_buyer_reply(reply, 'platform_plan_starter' if existing_customer else 'platform_apply', question)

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
    first = bool(re.search(r'\b(?:first month|upfront|up front|to get started|initial (?:payment|cost)|'
                           r'startup cost)\b', question, re.I)
                 and (credit or re.search(r'\b(?:first month|cost|total|pay|charge\w*|price|how much|payment)\b',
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

    plan = explicit_plan(question) or explicit_plan(prior) or plans[0]
    lines = []
    if keep_number_q:
        lines.append(
            'Yes — you can keep and bring your own business phone number (or rent one from a provider) for WhatsApp '
            'on Business or Scale, or experimental phone calling on Scale; number rental and Meta/Twilio provider '
            'charges are separate.'
        )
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
    existing_customer = bool(re.search(r'\b(?:already\s+approved|existing\s+account|my\s+subscription|switch\s+plan)\b', question, re.I))
    if first and plan['purchasable']:
        dest_id = ('platform_plan_' + plan['id']) if existing_customer else 'platform_apply'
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
        return summary + ', with separately prepaid AI credit starting from £10.'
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

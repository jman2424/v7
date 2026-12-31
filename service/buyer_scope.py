"""Resolve short, public plan questions before retail search or model generation."""
from difflib import get_close_matches
import re

from service import plan_catalog

_PLAN_WORDS = {'plan', 'plans', 'subscription', 'subscriptions', 'membership', 'memberships',
               'pricing', 'tiers', 'packages', 'options', 'prices', 'rates'}
_PERIOD = {'monthly', 'month', 'recurring'}
_SETUP = {'setup', 'assistance', 'onboarding', 'installation'}
_CREDIT = {'credit', 'credits', 'tokens', 'topup'}
_FILLER = set('hi hey hello please can could you tell show give list explain me i we want to see know '
              'what whats s are is do does it that this those they have offer available how much cost costs '
              'your the a an for of v7 vertex seven and about per each fees fee price just only no mean '
              'meant actually sorry instead ones pay every billed which any there all different got'.split())


def _words(text):
    words = re.findall(r"[a-z0-9]+|[£$€:/]", text.casefold())
    for i, word in enumerate(words):
        if len(word) >= 7 and word.startswith(('me', 'su')):
            similar = get_close_matches(word, ('memberships', 'membership', 'subscription', 'subscriptions'),
                                        n=1, cutoff=.83)
            if similar:
                words[i] = similar[0]
    return set(words)


def _topic(words):
    if words & _CREDIT:
        return 'credit'
    if words & _PERIOD and 'not' in words and words & _SETUP:
        return 'plans'
    if words & _SETUP:
        return 'setup'
    if words & (_PLAN_WORDS | _PERIOD | {'subscribe', 'starter', 'scale', 'signup', 'apply'}) or {'sign','up'} <= words:
        return 'plans'
    return ''


_BROWSE = set('see view browse compare comparison comparing vs versus differences difference details breakdown '
              'overview link url page website site find read look explore check out access'.split())
_DETAILS = set('include included includes features covers cover comes come contain contains inclusions '
               'benefits offer offers provide provides'.split())


def wants_application(question, prior):
    words = _words(question)
    if words & {'not', 'never', 'without', 'before', 'don', 'dont'}:
        return False
    if words & {'view', 'compare', 'browse', 'details', 'included', 'features', 'cost', 'costs', 'much', 'price', 'pricing'}:
        return False
    if words & {'apply', 'buy', 'purchase', 'pay', 'subscribe', 'signup', 'join'} or {'sign', 'up'} <= words:
        return True
    if ('get' in words and not words & (_BROWSE | _DETAILS)
            and (words & {'where', 'how'} or re.search(r"\bwe['\u2019]re can i get (?:a|the) subscription\b", question, re.I))):
        return True
    if prior and words & {'link', 'url', 'again'} and not words - (_FILLER | {'link', 'url', 'again', 'send'}):
        return wants_application(prior[-1], prior[:-1])
    return False


def _plan_selection(prior, names):
    """Carry a selection through dependent turns only while the plan topic is active."""
    active = False
    selected = set()
    references = _DETAILS | {'where', 'get', 'buy', 'purchase', 'link', 'url', 'send', 'again', 'in', 'with'}
    for turn in prior:
        tokens = _words(turn)
        topic = _topic(tokens)
        if topic:
            active = topic == 'plans'
            selected = tokens & names if active else set()
        elif active and tokens & names and not tokens - (names | _FILLER | _DETAILS | _BROWSE):
            selected = tokens & names
        elif not tokens & references or tokens - (_FILLER | references) or tokens & {'each', 'all'}:
            active = False
            selected = set()
    return selected


def short_buyer_answer(question, plans, prior, money, *, track_selection=False):
    """Only handle simple, single-topic requests. Preserve the detailed quote and fit paths."""
    words = _words(question)
    last = _words(prior[-1]) if prior else set()
    previous = ''
    followup = {'included', 'includes', 'include', 'get', 'each', 'differences', 'features',
                'where', 'buy', 'purchase', 'link', 'url', 'send', 'in', 'with', 'again'}
    for turn in reversed(prior[-3:]):
        tokens = _words(turn)
        previous = _topic(tokens)
        if not previous and 'business' in tokens and tokens & (_BROWSE | _DETAILS | {'price','cost','much','buy'}):
            previous = 'plans'
        if previous or not tokens & followup or tokens - (_FILLER | followup):
            break
    names = {p['name'].casefold() for p in plans}
    if track_selection:
        selection = _plan_selection(prior, names)
        if selection:
            previous, last = 'plans', selection
    topic = _topic(words)
    browse = bool(words & _BROWSE or {'show', 'plans'} <= words
                  or 'get' in words and words & _PLAN_WORDS and 'what' not in words)
    named_followup = previous == 'plans' and words & names and not words - (
        names | {'what', 'about', 'and', 'the', 'plan', 'how', 'please'})
    details = bool(named_followup or words & (_DETAILS - {'offer'}) or {'get', 'what'} <= words
                   or 'offer' in words and words & names)
    purchase = wants_application(question, prior)
    context = words & (_PLAN_WORDS | names) or previous == 'plans'
    if (context and not purchase and (browse or details or len(words & names) > 1)
            and not words - (_FILLER | names | _PLAN_WORDS | _PERIOD | _BROWSE | _DETAILS |
                {'in','with','get','between','one','them','send','where','again','at','on','take',
                 'more','us','like','would','there','go','direct','tier','package','from','before','buy','apply','subscribe','not','d','let','into','full','don','dont','yet'})):
        selected = words & names
        if not selected and not words & (_PLAN_WORDS | {'each','all','them','differences'}):
            selected = last & names
        lines = []
        for plan in plans:
            if selected and plan['name'].casefold() not in selected:
                continue
            if not plan['purchasable']:
                lines.append(f"{plan['name']} is not open for new subscriptions.")
                continue
            n = plan['locations']
            lines.append(f"{plan['name']} ({money(plan['monthly_pence'])}/month) — {plan['channel_summary']}, "
                         f"{n} location{'s' if n != 1 else ''}, {plan['staff_accounts']} staff accounts "
                         f"and {plan['analytics'].lower()} analytics.")
        if plan_catalog.vat_percent() or plan_catalog.stripe_automatic_tax_enabled():
            lines.append('Prices are before VAT.')
        return '\n\n'.join(lines), 'platform_plans' if browse else ''
    management = {'manage', 'change', 'update', 'switch'}
    if (words & management and words & {'subscription', 'plan'} and words & {'where', 'how', 'link', 'page'}
            and not words - (_FILLER | management | {'my','our','subscription','plan','where','link','page'})):
        return 'Sign in and open Subscription to review your options. Nothing has changed.', 'platform_subscription'
    if words & {'link', 'url', 'apply', 'buy', 'purchase', 'get', 'subscribe', 'join'}:
        if 'no' in words and not words & (_PLAN_WORDS | _PERIOD):
            return None
        if words & {'buy','purchase','get','link','url'} and not topic and not previous and 'it' in words and not words & names:
            return 'Which page do you need, plans, setup or AI credit?', ''
        if words & {'subscribe', 'join', 'apply'} and not topic:
            topic = 'plans'
        action_words = {'where', 'send', 'link', 'url', 'apply', 'buy', 'purchase', 'get', 'subscribe',
                        'now', 'd', 'like', 'would', 'join', 'start', 'one', 'there', 'please', 'again'}
        if not words - (_FILLER | action_words | _PLAN_WORDS | _PERIOD | names) and (
                words & {'link', 'url', 'buy', 'purchase', 'subscribe', 'apply', 'join'} or words & {'where', 'how'}):
            if not topic and previous == 'credit':
                return 'Review AI credit options and usage prices.', 'platform_credit_terms'
            if not topic and previous == 'setup':
                return 'Ask the team about optional setup assistance.', 'platform_contact'
            if words & names and not any(p['purchasable'] and p['name'].casefold() in words for p in plans):
                return 'That plan is not open for new subscriptions.', ''
            if topic == 'plans' or words & names or (not topic and previous == 'plans'):
                if not topic and last & names and not any(p['purchasable'] and p['name'].casefold() in last for p in plans):
                    return 'That plan is not open for new subscriptions.', ''
                if not purchase:
                    return 'Compare the current subscription plans here.', 'platform_plans'
                if not any(p['purchasable'] for p in plans):
                    return 'No plans are open for new subscriptions right now.', 'platform_contact'
                selected = words & names or (last & names if not words & _PLAN_WORDS else set())
                if len(selected) == 1:
                    plan = next(p for p in plans if p['name'].casefold() in selected)
                    if not plan['purchasable']:
                        return f"{plan['name']} is not open for new subscriptions.", ''
                    return (f"Applying is free. After approval, sign in and choose {plan['name']} in Subscription.",
                            'platform_apply')
                return ('Apply for free first. After approval, sign in and choose a plan in Subscription.',
                        'platform_apply')
            if not topic and not previous and words & {'it', 'that', 'link', 'url'}:
                return 'Which page do you need, plans, setup or AI credit?', ''
        return None

    if words - (_FILLER | _PLAN_WORDS | _PERIOD | _SETUP | _CREDIT | names |
                {'ai', 'include', 'includes', 'included', 'one', 'off', 'time', 'optional', 'not'}):
        return None
    # Negative corrections choose the requested topic, never the rejected one.
    if 'not' in words:
        if not (words & _PERIOD and re.search(r'\bnot (?:the )?(?:setup|assistance|onboarding)\b', question, re.I)):
            return None
        topic = 'plans'
    if topic == 'credit':
        if not words & _SETUP and words & {'included', 'include', 'includes'}:
            return ('Yes. Starter and Business include £10 of AI credit each paid month, and Scale includes £20. '
                    'A 14-day trial includes £1 of free AI credit. Extra credit can be bought if you need more.'), ''
        return None
    if topic == 'setup':
        if words & (_PERIOD | _PLAN_WORDS) or not words & {'fees', 'fee', 'price', 'cost', 'costs', 'much', 'assistance'}:
            return None
        from service.platform_promotions import public_flags
        if not public_flags()['assistance_enabled']:
            return 'New setup assistance purchases are paused. You can set up V7 yourself.', ''
        prices = {p['setup_pence'] for p in plans if p['purchasable']}
        if len(prices) == 1:
            return f'Setup assistance is optional and costs {money(prices.pop())} once.', ''
        return None

    if not topic and previous == 'plans' and words & {'price','cost','costs','much'}:
        words.add('monthly')
        topic = 'plans'
    if not topic and not (words & names and words & {'price', 'cost', 'costs', 'much'}):
        return None
    if words & _PERIOD and not words & (_PLAN_WORDS | names) and previous == 'credit' and 'no' not in words:
        return 'Do you mean the monthly subscription or monthly AI credit?', ''
    if not words & (_PERIOD | names | (_PLAN_WORDS - {'options'})):
        return None
    if words & {'one', 'off', 'time', 'include', 'included', 'includes'}:
        return None
    named = words & names
    if not named and not words & (_PLAN_WORDS - {'pricing','prices','rates'}) and (previous == 'plans' or last & names):
        named = last & names
    live = [p for p in plans if p['purchasable'] and (not named or p['name'].casefold() in named)]
    if not live:
        requested = next((p['name'] for p in plans if p['name'].casefold() in named), 'That plan')
        return f'{requested} is not open for new subscriptions right now.', ''
    prices = ', '.join(f"{p['name']} {money(p['monthly_pence'])}" for p in live)
    tax = ' before VAT' if plan_catalog.vat_percent() or plan_catalog.stripe_automatic_tax_enabled() else ''
    availability = ' Open for new subscriptions.' if 'available' in words else ''
    return f'{prices} per month{tax}.{availability}', ''


# Match explicit navigation requests to owner-authored labels and purposes.
# Imported page text cannot designate a checkout or a booking destination.
_ACTIONS = {
    'services': (r'services?', 'Here is the services page.'),
    'booking': (r'book(?:ing|ings)?|schedule|appointments?', 'Here is the booking page.'),
    'quote': (r'quotes?|estimates?', 'Here is the quote page.'),
    'policy': (r'polic(?:y|ies)|terms', 'You can read the policy here.'),
    'support': (r'contact|support', 'You can contact the team here.'),
    'subscription': (r'subscriptions?|memberships?|sign up|signup|purchase', 'Review the signup details here.'),
}


def requested_page(question, configured, history=()):
    """Only resolve requests for a destination, never perform an operation."""
    text = ' '.join(question.casefold().split()).strip(' ?.!')
    text = re.sub(r'^(?:can|could|would) you (?:please )?', '', text)
    if re.fullmatch(r'(?:(?:please )?(?:send|show|give|resend)(?: me)? )?(?:that |the |a )?(?:link|url|page)(?: again)?(?: please)?', text):
        # Replay only the immediately preceding page request, never a stored URL.
        recent = (history or [])[-6:]
        for index in range(len(recent) - 1, -1, -1):
            turn = recent[index]
            if not isinstance(turn, dict) or turn.get('role') != 'user':
                continue
            previous = turn.get('content', '')
            if not isinstance(previous, str):
                break
            return requested_page(previous, configured, recent[:index])
        return None
    correction = re.match(r'^(?:actually[ ,]+|no[ ,]+|i meant )+', text)
    if correction:
        text = text[correction.end():]
        if history and re.fullmatch(r'(?:the )?(?:booking|quote|estimate|services?)', text):
            text += ' link'
    text = re.sub(r'^(?:please )?(?:send|show|give)(?: me)? (?:a |the )?link (?:to|for) ', 'link to ', text)
    if not re.fullmatch(
        r'(?:(?:please )?(?:send|show|give)(?: me)? |(?:where|how) (?:can|do) (?:i|we) |'
        r'where (?:is|are) |(?:a |the )?link (?:to|for) )?'
        r'(?:get |request |read |find |see |contact |reach )?(?:(?:a|an|the|your) )?'
        r'(?:services?|book(?:ing| an appointment)?|schedule|appointments?|quote|estimate|(?:privacy |returns? |refund )?policy|'
        r'terms|support|contact|subscription|membership|sign up|signup)(?: (?:page|link|url|form|details))?(?: please)?', text):
        return None
    if not re.search(r'\b(where|how|link|url|page|form|send|find|read|reach)\b', text):
        return None
    for kind, (pattern, lead) in _ACTIONS.items():
        if not re.search(r'\b(?:'+pattern+r')\b', text):
            continue
        matches = []
        for row in configured:
            if not row.get('enabled'):
                continue
            label = ' '.join((row['id'].replace('_', ' '), row['label'])).casefold()
            if kind == 'services' and re.search(r'\b(?:book|booking|quote|estimate|support|contact)\b', label):
                continue
            if kind != 'services':
                label += ' ' + row.get('purpose', '').casefold()
            if not re.search(r'\b(?:'+pattern+r')\b', label):
                continue
            if kind == 'policy' and any(word in text and word not in label for word in ('privacy','return','refund')):
                continue
            matches.append(row)
        if len(matches) == 1:
            return lead, matches[0]
        if len(matches) > 1:
            return 'Which page do you mean, ' + ' or '.join(row['label'] for row in matches[:2]) + '?', None
        if kind != 'support':
            return 'I don’t have a verified page for that. Please ask the team for the direct link.', None
    return None


def tenant_membership_reply(question, history, faq_rows, destinations):
    """Use a unique, public membership FAQ. Never infer prices from other tenants or web imports."""
    membership = {'membership', 'memberships', 'subscription', 'subscriptions'}
    details = {'include', 'included', 'includes', 'features', 'in', 'with', 'get'}
    allowed = _FILLER | membership | _PERIOD | details | {'pricing', 'rates', 'prices'}
    words = _words(question)
    recent = [_words(turn['content']) for turn in (history or [])[-6:]
              if isinstance(turn, dict) and turn.get('role') == 'user' and isinstance(turn.get('content'), str)]
    context = False
    for turn_words in reversed(recent):
        if (turn_words & {'buy','get','where','link'} and
                not turn_words - (_FILLER | {'where','buy','get','link','send','again'})):
            continue
        if turn_words - allowed:
            break
        if turn_words & membership:
            context = True
            break
        if not turn_words & details:
            break
    if context and 'link' in words and not words - (_FILLER | {'link','send','again'}):
        return requested_page('subscription link', destinations)
    if context and words & {'where','how'} and words & {'buy','get','join','subscribe','apply'} and not (
            words - (_FILLER | {'buy','get','where','join','subscribe','apply'})):
        return requested_page('subscription link', destinations)
    if not words or words - allowed or not (words & membership or context and words & (details | _PERIOD)):
        return None
    if 'get' in words and 'what' not in words:
        return None
    answers = set()
    for row in faq_rows():
        key = _words(row.get('q') or row.get('question') or '')
        answer = row.get('a') or row.get('answer') or ''
        if (key & membership and not key - allowed and bool(key & details) == bool(words & details)
                and answer and not re.search(r'https?://|www\.', answer, re.I)):
            answers.add(answer)
    if len(answers) == 1:
        return answers.pop(), None
    return None

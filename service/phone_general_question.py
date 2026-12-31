"""Resolve public spoken questions and references without granting account actions."""
import re


def spoken(text):
    """Remove conversational framing only at the edges of a single utterance."""
    value = ' '.join(text.casefold().replace('’', "'").split()).rstrip('?.!')
    value = re.sub(r'^(?:(?:hi|hey|hello|okay|ok|and|also|so|sorry|please)[, ]+)+', '', value)
    value = re.sub(r'^(?:(?:can|could|would) you (?:please )?)?'
                   r'(?:(?:tell|show|give) (?:me|us)|explain|talk (?:me|us) through) '
                   r'(?:(?:a bit |more )?about )?', '', value)
    return re.sub(r',? please$', '', value)


def discovery_question(text, agent, history):
    """Map one missing detail to approved speech. Never play free-form clarification prose."""
    from service.channel_sales import PHONE_QUESTIONS, phone_discovery

    if agent.get('_response_kind') != 'clarification':
        return None
    if text not in PHONE_QUESTIONS:
        if (not re.fullmatch(r"(?:what|which|how|when|where) [a-z '’-]{2,100}\?", text, re.I)
                or re.search(r'\b(?:and|password|credentials|account|card|payment|invoice|refund|book|cancel)\b', text, re.I)):
            return None
        topics = set(re.findall(r'\b(service|option|model|location|budget|people)s?\b', text.lower()))
        if len(topics) != 1:
            return None
        topic = topics.pop()
        text = next((q for q in PHONE_QUESTIONS if topic in q.lower().split()), '')
    if history and history[-1].get('role') == 'assistant' and history[-1].get('content') == text:
        return None
    return text if phone_discovery(text, agent) else None


def plan_scope(answer, prior):
    """Keep only IDs, in spoken order, from deterministic catalogue replies."""
    from service.plan_catalog import public_plans

    if answer == _PLAN_QUESTION:
        return {'options': prior.get('options', []), 'clarifying': True}
    shown = []
    for plan in public_plans():
        match = re.search(r'\b' + re.escape(plan['name']) + r'\b', answer)
        if match:
            shown.append((match.start(), plan['id']))
    ids = [key for _, key in sorted(shown)]
    if len(ids) == 1:
        previous = prior.get('options', [])
        return {'options': previous if ids[0] in previous else ids, 'selected': ids[0]}
    return {'options': ids} if ids else {}


def simple_calculation(question):
    """Answer a standalone, bounded integer question without AI or business data."""
    numerals = dict(zip(
        ('zero', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten'),
        range(11),
    ))
    operand = r"[0-9]{1,4}|" + "|".join(numerals)
    match = re.fullmatch(
        rf"(?:what(?:'s| is) )?({operand})\s*(plus|minus|[+-])\s*({operand})[?.!]?",
        question.casefold().replace('’', "'").strip(),
    )
    if not match:
        return ''
    left, op, right = match.groups()
    a = int(left) if left.isdecimal() else numerals[left]
    b = int(right) if right.isdecimal() else numerals[right]
    return f"{a + b if op in ('plus', '+') else a - b}."


def instant_turn(tenant, payload, previous, *, load_faq=None):
    """Keep contextual pricing on the worker and bridge instant lists to it."""
    from service.public_faq_content import public_phone_answer

    question = payload['text']
    prior = previous.get('phone_scope', {})
    calculated = simple_calculation(question)
    if calculated:
        return calculated, {**payload, 'phone_reply_verified': True,
                            'public_plan_context': bool(previous.get('public_plan_context')),
                            'phone_scope': prior}
    value = spoken(question)
    if load_faq and re.fullmatch(r"what (?:are your (?:opening|business) hours|time do you (?:open|close)|"
                                 r"is your (?:address|location|opening time|closing time))|"
                                 r"when do you (?:open|close)|how long does (?:delivery|shipping) take", value):
        from service.faq_integrity import exact_routine_answer
        answer = exact_routine_answer(value, load_faq)
        if answer and re.fullmatch(r"[A-Za-z0-9 .,:'’–-]{1,200}", answer) and not re.search(
                r"\d{5}|\b(?:account|payment|password|booked|refund|invoice|confirmed|private|card|code)\b", answer, re.I):
            return answer, {**payload, 'phone_reply_verified': True, 'phone_public_reply': True}
    from service import subscriptions
    if (prior.get('discovery') or 'calls' in value) and subscriptions.internal_business(tenant):
        from service.phone_discovery import discovery
        state = prior.get('discovery', {})
        if state.get('stage') == 'apply' and value in {'yes', 'yes please', 'yeah', 'go on'}:
            question = 'how do i apply'
        else:
            result = discovery(value, state)
            if result:
                reply, facts = result
                scope = plan_scope(reply, prior)
                if facts:
                    scope['discovery'] = facts
                return reply, {**payload, 'phone_reply_verified': True,
                               'public_plan_context': bool(scope.get('options')), 'phone_scope': scope}
    # Whole questions about a named public plan need neither conversation
    # history nor model inference. Re-read the current catalogue every turn.
    if not prior.get('discovery') and subscriptions.internal_business(tenant):
        from service.usage_policy import CLARIFY_SEND, platform_policy, resolve
        usage = resolve(question, [], platform_policy(), pending_send=previous.get('clarify_send') is True)
        if usage:
            return usage, {**payload, 'phone_reply_verified': True, 'clarify_send': usage == CLARIFY_SEND}
        direct = _direct_plan_answer(value, prior)
        if direct:
            return direct, {**payload, 'phone_reply_verified': True, 'phone_public_reply': True,
                            'public_plan_context': True,
                            'phone_scope': plan_scope(direct, prior)}
    dependent = re.search(r'\b(?:it|that|this)\b', question, re.I) and re.search(
        r'\b(?:cost|much|price)\b', question, re.I)
    worker = previous and 'public_plan_context' not in previous
    if not ((dependent and (worker or prior)) or (prior.get('selected') and _PRICE.fullmatch(spoken(question)))):
        reply = public_phone_answer(tenant, question, plan_context=bool(previous.get('public_plan_context')))
        if reply:
            scope = plan_scope(reply, {}) if reply.startswith('Per month,') or ' includes ' in reply else {}
            if reply.startswith('On ') and 'choose Take over' in reply:
                scope = plan_scope(reply, prior)
            if reply.startswith('Yes. Starter and Business include'):
                # A side question about included credit doesn't change which plan was selected.
                scope = prior
            return reply, {**payload, 'phone_reply_verified': True, 'phone_public_reply': True,
                           'public_plan_context': bool(scope), 'phone_scope': scope}
    return '', {**payload, 'phone_prior': prior} if prior else payload


_PLAN_QUESTION = 'Which plan would you like to hear about?'
_PRICE = re.compile(r"(?:how much(?: (?:do you charge|(?:is|for) (?:it|this|that)(?: one)?|"
                    r"(?:would|does) (?:it|that|this) cost(?: me| us)?|would (?:it|that) be))?|"
                    r"what (?:do you charge|(?:does|would) (?:it|that) cost)|what(?:'s| is) (?:the|its) (?:price|cost))"
                    r"(?: monthly| (?:a|per|each) month)?")
_DETAIL = re.compile(r"what (?:does|do) (.+) (?:include|cover)|(?:what(?:'s| is) included(?: in| with)?|"
                     r"what (?:comes|do (?:i|we) get) with|what do (?:i|we) get)(?: (.+))?")
_CORRECTION = re.compile(r'^(?:(?:no|sorry|actually|instead|i mean|i meant)[, ]+)+')
_OVERVIEW = re.compile(r"(?:what(?: (?:kind|sort|types?) of)?(?: (?:services|products|solutions))? "
                       r"(?:(?:do |can )?you(?: guys)?(?: actually)? (?:offer|provide|do|sell|have)"
                       r"(?: (?:for )?(?:me|us|my business|our business))?|"
                       r"are available)|(?:your|the) (?:services|products|offerings))")
_PROMOTIONS = re.compile(
    r"(?:(?:(?:what|which)(?: are| (?:kind|sort|types?) of)?|do you (?:have|run)|have you got|are there) )?"
    r"(?:(?:any|your|the|special|current|active|latest|available) )*(?:offers|deals|discounts|promotions)"
    r"(?: (?:do you (?:have|run|offer)|are available|have you got|available|running))?"
    r"(?: (?:right now|at the moment|today|currently))?")


def consultation_turn(question, history, depth, prior):
    """Use the existing adviser, including after a spoken headcount correction."""
    from service.platform_offer_knowledge import _WORD_ALT, channel_consultation

    def normalize(text, previous):
        value = spoken(text)
        # Spoken descriptions of a requirement, not a request to place a call.
        calls = re.fullmatch(
            r"(?:i(?:'m| am) looking for|we(?:'re| are) looking for|(?:i|we) (?:need|want)) "
            r"(?:someone|something|an? (?:ai )?(?:assistant|receptionist|bot)) "
            r"(?:to|that can|who can) (?:answer|handle|take) (?:my |our |the )?(?:phone |incoming )?calls", value)
        if calls:
            return 'i need phone calls'
        corrected = re.sub(r'^make that ', '', _CORRECTION.sub('', value))
        count = rf'(?:[1-9]\d{{0,3}}|{_WORD_ALT})'
        if corrected != value and re.fullmatch(rf'{count} (?:employees?|people|staff(?: accounts?)?)', corrected):
            return corrected.split()[0] + ' staff'
        if corrected != value and re.fullmatch(count, corrected) and re.fullmatch(
                rf'(?:{count})(?: (?:staff(?: accounts?)?|employees?|people))?', previous):
            return corrected + ' staff'
        return value

    rows = []
    previous = ''
    for row in history:
        if row.get('role') == 'user':
            previous = normalize(row['content'], previous)
            row = {**row, 'content': previous}
        rows.append(row)
    value = normalize(question, previous)
    if re.fullmatch(r'how (?:do you|does (?:it|this|v7)) work', value) and not prior and not depth:
        return ('You add your business information, then the assistant uses it to answer customer questions. '
                'Where do you get the most enquiries, on your website, WhatsApp, email or calls?', '')
    if depth and _PRICE.fullmatch(value):
        value = 'how much'
    return channel_consultation(value, rows, depth)


def _plan_feature(value, prior, plans):
    """Answer one follow-up about a selected public plan without assuming a purchase."""
    from service.plan_catalog import get_plan, includes_channel

    feature = re.fullmatch(
        r"(?:(?:does|would) (?:it|that|this)(?: (?:one|plan))? (?:also )?(?:include|cover|support|come with)|"
        r"(?:can (?:i|we) (?:use|get)|do (?:i|we) get)) "
        r"(whats ?app|e-?mail|(?:phone )?calls?|phone(?: answering)?|website chat)"
        r"(?: (?:too|as well|with (?:it|that|this)))?", value)
    capacity = re.fullmatch(
        r"how many (staff(?: members| accounts)?|people|users|locations|branches|sites) "
        r"(?:(?:can|could) (?:use|access) (?:it|that|this)|(?:can|do) (?:we|i) (?:have|add|get)|"
        r"(?:does|will) (?:that|it|this) (?:cover|include|support)|are included)(?: (?:on|with) (?:it|that|this))?",
        value)
    if not (feature or capacity) or not prior.get('options'):
        return None
    plan = next((p for p in plans if p['id'] == prior.get('selected')), None)
    if not plan:
        return None if prior.get('clarifying') else _PLAN_QUESTION
    name = plan['name']
    if not plan['purchasable']:
        return f"{name} is not open for new subscriptions."
    if capacity:
        if capacity[1] in {'locations', 'branches', 'sites'}:
            return f"{name} covers up to {plan['locations']} location" + ('s.' if plan['locations'] != 1 else '.')
        return f"{name} includes up to {plan['staff_accounts']} staff accounts besides the owner."
    requested = feature[1].replace(' ', '').replace('-', '')
    channel = {'websitechat': 'web', 'whatsapp': 'whatsapp', 'email': 'email'}.get(requested, 'phone')
    label = {'web': 'website chat', 'whatsapp': 'WhatsApp', 'email': 'email', 'phone': 'phone answering'}[channel]
    if includes_channel(get_plan(plan['id']), channel):
        extra = " You'll need your own number and provider setup. Provider charges are separate." if channel in {
            'phone', 'whatsapp'} else ''
        if channel == 'phone':
            label = 'experimental phone answering'
        return f"Yes, {name} includes {label}.{extra}"
    return f"No, {name} doesn't include {label}. It covers {plan['channels'].replace('(experimental)', 'in testing')}."


def _plan_prices(plans):
    from service.platform_offer_knowledge import _money

    prices = [f"{p['name']} is {_money(p['monthly_pence'])}" for p in plans if p['purchasable']]
    if not prices:
        return 'There are no plans open for new subscriptions right now.'
    return (', '.join(prices) + ' per month before applicable tax. Each paid month includes AI credit for the plan. '
            'A 14-day trial includes 1 pound of free AI credit.')


def _direct_plan_answer(value, prior):
    from service.plan_catalog import public_plans

    plans = public_plans()
    for plan in plans:
        name = plan['name']
        subject = rf"(?:the )?{re.escape(name.casefold())}(?: plan| subscription)?"
        price = re.fullmatch(
            rf"(?:how much (?:is {subject}|does {subject} cost)|what(?:'s| is) the price of {subject})"
            r"(?: (?:per month|a month|monthly))?", value)
        detail = re.fullmatch(
            rf"(?:what does {subject} (?:include|cover)|what(?:'s| is) included (?:in|with) {subject}|"
            rf"what do (?:i|we) get with {subject})", value)
        if not price and not detail:
            continue
        if not plan['purchasable']:
            return f"{name} is not open for new subscriptions."
        if price:
            return _plan_prices([plan])
        channels = plan['channel_summary'].replace('(experimental)', 'in testing')
        locations = plan['locations']
        return (f"{name} includes {channels}. You get {plan['staff_accounts']} staff accounts, "
                f"{locations} location{'s' if locations != 1 else ''} and {plan['analytics'].lower()} analytics.")
    if prior.get('selected'):
        # Resolve a follow-up only against the plan on this verified call.
        return _plan_feature(value, prior, [{**p, 'channels': p['channel_summary']} for p in plans])
    return None


def platform_turn(tenant, question, prior, history, terms):
    """Use only IDs for references. All details come from this turn's public catalogue."""
    from service.buyer_scope import _plan_selection
    from service.grounded_conversation import _option_number
    from service.platform_offer_knowledge import _recent_buyer_questions, automatic_setup_answer

    plans = terms['plans']

    def channels():
        return ' '.join(f"{p['name']} includes {p['channels'].replace('(experimental)', 'in testing')}."
                        for p in plans if p['purchasable'])

    value = spoken(question)
    if _OVERVIEW.fullmatch(value):
        return ('Vertex Seven uses your business information to answer customer questions '
                'when your team is busy. ' + channels()).strip()
    if _PROMOTIONS.fullmatch(value):
        return automatic_setup_answer(question, tenant, all_offers=True)
    if re.fullmatch(r'(?:(?:what|which)(?: (?:sort|kind|types?) of)? |what are )?'
                    r'(?:(?:the|your|different|monthly) )*(?:packages|plans|memberships|subscriptions|options|my options|prices|rates|pricing)'
                    r'(?: (?:do )?you(?: guys)? (?:offer|have|provide)| are available)?', value):
        return _plan_prices(plans)

    if prior is None:
        # Previews and direct worker turns have no durable provider operation.
        # Respect the same buyer topic boundaries as the existing dispatcher.
        names = {p['name'].casefold(): p['id'] for p in plans}
        selected = _plan_selection(_recent_buyer_questions(history, full_session=True), set(names))
        prior = {'selected': names[selected.pop()]} if len(selected) == 1 else {}
    options = prior.get('options', [])
    feature = _plan_feature(value, prior, plans)
    if feature:
        return feature
    price = _PRICE.fullmatch(value)
    detail = _DETAIL.fullmatch(value)
    if price and not prior:
        return _plan_prices(plans)
    if detail:
        value = detail[1] or detail[2] or 'it'
    value = _CORRECTION.sub('', value)
    value = re.sub(r'^(?:what about |how about |about )?(?:the )?', '', value)
    name = re.sub(r' (?:one|plan|package|tier)$', '', value)
    key = next((p['id'] for p in plans if p['name'].casefold() == name), None)
    if not key and (options or detail or price):
        number = _option_number(value)
        if number and number <= len(options):
            key = options[number - 1]
        elif price or (detail and value in {'it', 'that', 'this', 'that one', 'this one'}):
            key = prior.get('selected')
            if not key and not prior.get('clarifying'):
                return _PLAN_QUESTION
        elif detail and value in {'each', 'each one', 'they', 'them'}:
            return channels()
    chosen = next((p for p in plans if p['id'] == key), None)
    if chosen:
        if not chosen['purchasable']:
            return f"{chosen['name']} is not open for new subscriptions."
        answer = _plan_prices([chosen])
        if price:
            return answer
        locations = chosen['locations']
        return (f"{answer} It includes {chosen['channels']}, {locations} location"
                f"{'s' if locations != 1 else ''}, {chosen['staff_accounts']} staff accounts "
                f"and {chosen['analytics'].lower()} analytics.")
    return None


def _policy_topic(text):
    """Whole question only. Preserve fee conditions and distinguish estimates from quotes."""
    value = spoken(text)
    policy = re.fullmatch(r"(?:(?:what(?:'s| is)|about) )?(?:your|the) "
                          r"(refund|returns?|cancellation) policy", value)
    if policy:
        return policy[1].rstrip('s') + ' policy'
    offered = re.fullmatch(r"(?:do|does) (?:you|the (?:business|shop|company|team)) "
                           r"(?:do|offer|give|provide|have) (?:any )?(free |no[- ]obligation )?"
                           r"(quotes?|estimates?|refunds?|invoices?)", value)
    if offered:
        return (offered[1] or '').replace('-', ' ') + offered[2].rstrip('s')
    free = re.fullmatch(r'are (?:your )?(quotes|estimates) free', value)
    return 'free ' + free[1].rstrip('s') if free else None


def is_general_policy_question(text):
    return bool(_policy_topic(text))


def _faq_topic(text):
    value = spoken(text)
    hours = re.fullmatch(r'(?:when|what time) (?:do )?you (open|close)', value)
    if hours:
        return hours[1]
    policy = _policy_topic(value)
    if policy:
        return policy
    service = re.fullmatch(r'do you (?:offer|provide) ([a-z][a-z -]{1,70})', value)
    if service and not re.search(r'\b(?:my|our|and|or|book|cancel|payment|card|account|invoice|refund|quote|'
                                 r'discount|promo|price|plan|subscription|code|password|deposit|credit)\w*\b', service[1]):
        return 'service:' + service[1]
    return None


def _public_faq(runtime, question):
    from service.faq_integrity import exact_routine_answer

    topic = _faq_topic(question)
    if not topic:
        return exact_routine_answer(spoken(question), runtime._optional_faq_rows)
    answers = {str(row.get('a') or row.get('answer') or '').strip()
               for row in runtime._optional_faq_rows()
               if _faq_topic(row.get('q') or row.get('question') or '') == topic}
    if len(answers) == 1:
        answer = answers.pop()
        if len(answer) <= 350 and not re.search(
                r'https?:|www\.|@|[<>£$€{}]|\b(?:click|tap|button|password|your (?:refund|account|invoice)|'
                r'confirmed|processed|approved|issued|booked)\b', answer, re.I):
            return answer
    return None


def _service(item):
    from service.channel_sales import listed_price

    return listed_price(item) and any(str(item.get(key)).casefold() in {'service', 'services'}
                                      for key in ('_category_id', '_category_name'))


def owner_turn(runtime, question, session):
    """Resolve one approved FAQ, named service, or a short list for clarification."""
    answer = _public_faq(runtime, question)
    if answer:
        return answer, {}, None
    value = spoken(question)
    if _PROMOTIONS.fullmatch(value) and runtime.offers:
        offers = runtime.offers.active()
        if offers:
            text = runtime.renderer._offers_reply({'offers': {'items': offers}})
            if not re.search(r'https?:|www\.|@|[<>{}]', text, re.I):
                return text, {}, None
    last = session.get('last_intent')
    followup = (session.get('sales_agent') or {}).get('phone_service_options')
    corrected = _CORRECTION.sub('', value)
    charge = re.fullmatch(r'(?:how much (?:do you charge )?|what do you charge )for (.+)', value)
    if charge:
        value = 'price of ' + charge[1]
    item = priced_service(runtime, value, last)
    if not item and (followup or (last == 'price_check' and corrected != value)):
        item = priced_service(runtime, 'price of ' + corrected, last)
    if item:
        return None, {}, item
    ambiguous = _PRICE.fullmatch(value) and last in {None, 'greeting', 'smalltalk'}
    if runtime.catalog and (ambiguous or _OVERVIEW.fullmatch(value)):
        services = [row for row in runtime.catalog.list_all_items() if _service(row) and row.get('sku')][:3]
        if services and all(re.fullmatch(r"[\w '&()/.-]{1,65}", row['name']) for row in services):
            labels = [row['name'] for row in services]
            if len(set(label.casefold() for label in labels)) == len(labels):
                listing = ', '.join(labels[:-1]) + ' and ' + labels[-1] if len(labels) > 1 else labels[0]
                return (f'Our services include {listing}. Which service are you interested in?',
                        {'phone_service_options': ['product:' + item['sku'] for item in services]}, None)
    return None, {}, None


def public_page(text, destinations):
    """Resolve directions only, never an instruction to book or produce a quote."""
    from service.buyer_scope import requested_page

    if not (re.search(r'\b(?:booking|book|appointments?|quote|estimate)\b', text, re.I)
            and re.search(r'\b(?:where|link|page|url|form)\b', text, re.I)):
        return None
    page = requested_page(text, destinations)
    return page if page and page[1] else None


def service_price(runtime, question, last_intent):
    item = priced_service(runtime, question, last_intent)
    if item:
        return runtime.renderer._format_item_line(item, runtime._catalog_currency())
    return None


def priced_service(runtime, question, last_intent):
    """Resolve a unique named service without treating a price check as a choice."""
    text = ' '.join(question.casefold().replace('’', "'").split()).rstrip('?.!')
    text = re.sub(r'^(?:hi|hey|hello|and|also|so)[, ]+|,? please$', '', text)
    match = re.fullmatch(r"(?:how much is|price (?:of|for)|what(?:'s| is) the (?:price|cost) of) (.+)", text)
    if not match:
        match = re.fullmatch(r'how much does (.+) cost', text)
    if not match and last_intent == 'price_check':
        match = re.fullmatch(r'(?:what about|(?:actually,? )?i meant|how about) (.+)', text)
    if not match or not runtime.catalog:
        return None
    names = {match[1], re.sub(r'^(?:a|an|the) ', '', match[1])}
    items = [row for row in runtime.catalog.list_all_items()
             if ' '.join(str(row.get('name') or '').casefold().split()) in names]
    if len(items) != 1:
        return None
    item = items[0]
    return item if _service(item) else None

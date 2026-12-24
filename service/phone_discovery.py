"""Short, call-scoped discovery for prospective V7 phone customers."""
import re

from service import plan_catalog
from service.platform_offer_knowledge import _NUMBER_WORDS, _WORD_ALT, _money

_TRADE = r'plumbing|electrical|building|roofing|cleaning|landscaping|heating|construction'
_OPEN = re.compile(
    rf"(?:(?:i|we) (?:run|own|have) an? (?P<trade>{_TRADE}) (?:business|company|firm)[,.]? (?:and )?)?"
    r"(?:(?:i'm|we're|i am|we are) (?:always |constantly |often )?missing|"
    r"(?:i|we) (?:keep missing|miss|can't answer|can't pick up)) "
    r"(?:(?:a lot of|too many|customer|new|phone|incoming) ){0,2}calls"
    r"(?: (?:when|while) (?:i'm|we're) (?:busy|working|on (?:a job|site)))?")
_COUNT = rf"(?:[1-9]\d{{0,3}}|{_WORD_ALT})"
_CORRECTION = re.compile(r"^(?:(?:actually|no|sorry|i meant?|make that|it's)[, ]+)+")


def _count(value):
    return int(value) if value.isdecimal() else _NUMBER_WORDS[value]


def _fit(state, objection):
    staff = state.get('staff', 0)
    plans = sorted((p for p in plan_catalog.public_plans() if p['purchasable']
                    and plan_catalog.includes_channel(p, 'phone') and p['staff_accounts'] >= staff),
                   key=lambda p: p['monthly_pence'])
    if not plans:
        return "I can't find an available phone plan that fits. The team can check the options with you."
    plan = plans[0]
    cost = plan['monthly_pence']
    team = f" and {staff} staff account{'s' if staff != 1 else ''}" if staff else ''
    budget = state.get('budget')
    lead = f"{plan['name']} covers experimental phone answering{team} at {_money(cost)} a month before tax."
    extras = "AI credit and phone provider charges are extra."
    if budget and cost > budget:
        return (f"The lowest subscription for calls is {_money(cost - budget)} over your "
                f"{_money(budget)} budget. {lead} {extras} Would website chat work instead?")
    if objection:
        return f"That's the lowest subscription covering calls. {lead} {extras} What's your monthly budget?"
    if not staff:
        return f"{lead} {extras} How many staff need access besides the owner?"
    return f"{lead} {extras} Would you like to know how to apply?"


def discovery(value, prior):
    """Match whole utterances only. Never use user prose as speech or authorise an action."""
    opening = _OPEN.fullmatch(value)
    if opening:
        trade = opening['trade']
        lead = f"When you're out on a {trade} job" if trade else "When you can't pick up"
        return (f"{lead}, are you mostly missing new enquiries or calls from existing customers?",
                {'stage': 'kind', 'trade': trade})
    if not prior:
        return None
    state = dict(prior)
    stage = state['stage']
    answer = _CORRECTION.sub('', value)
    kind = re.fullmatch(r"(?:(?:mostly|mainly|usually|it's|they're) )*(new|existing|current|both)"
                        r"(?: (?:ones|customers|jobs|clients|enquiries|leads))?", answer)
    if kind and (stage == 'kind' or value != answer):
        state.update(stage='volume', kind=kind[1])
        if kind[1] == 'new':
            example = "the areas you cover" if state.get('trade') else "the services you offer"
            pitch = f"While you're busy, the assistant could explain {example} and take a callback request."
        elif kind[1] == 'both':
            pitch = "It could answer common questions for both and take messages for your team."
        else:
            pitch = "It could answer routine questions like opening hours and pass anything job-specific to your team."
        return f"{pitch} Roughly how many calls do you miss a day?", state
    volume = re.fullmatch(rf"(?:(?:about|around|roughly|probably) )?({_COUNT})(?: calls?)?(?: (?:a|per) day)?", answer)
    if volume and stage == 'volume':
        state.update(stage='usage', daily=_count(volume[1]))
        return (f"At {state['daily']} a day, I'd start with the question you hear most. "
                "Is that usually about prices, availability or something else?", state)
    if stage == 'usage' and answer in {'price', 'prices', 'pricing', 'availability', 'both'}:
        state.update(stage='fit', topic=answer)
        example = ("share published prices" if answer not in {'availability', 'both'}
                   else "explain opening hours and take a request without promising a slot")
        return f"It can {example}. How many staff need access besides the owner?", state
    if stage == 'alternative' and answer in {'yes', 'yeah', 'yep', 'yes please', 'go on', 'website chat'}:
        plans = [p for p in plan_catalog.public_plans() if p['purchasable']
                 and plan_catalog.includes_channel(p, 'web') and p['monthly_pence'] <= state['budget']
                 and p['staff_accounts'] >= state.get('staff', 0)]
        if not plans:
            return "I can't match that budget and team size to an available website plan.", state
        plan = min(plans, key=lambda p: p['monthly_pence'])
        return (f"{plan['name']} includes website chat at {_money(plan['monthly_pence'])} a month before tax. "
                "AI credit is extra. It won't answer missed calls.", {})
    staff = re.fullmatch(rf"(?:we have |i have )?({_COUNT})(?: (?:staff(?: accounts?)?|employees?|people))?", answer)
    budget = re.fullmatch(r"(?:(?:(?:my|our) budget is|i can do|we can do|up to|about) )?"
                          r"£?([1-9]\d{0,4})(?: (?:quid|pounds?))?(?: (?:a|per) month| monthly)?", answer)
    objection = re.fullmatch(r"(?:(?:that's|that is|it's|a bit) )*(?:too )?(?:dear|expensive|much|pricey|steep)"
                             r"|(?:have you got )?anything cheaper", value)
    if budget and (stage == 'budget' or re.search(r"£|quid|pounds?|budget|month", answer)):
        state['budget'] = int(budget[1]) * 100
    elif staff and (stage in {'fit', 'staff'} or re.search(r'staff|employee|people', answer)):
        state['staff'] = _count(staff[1])
    elif not objection and not re.fullmatch(
            r"(?:how much(?: (?:is it|is that|would that cost|does it cost|a month))?|"
            r"what(?:'s| is) the (?:cost|price)|which plan(?: do i need)?|what would you recommend)", value):
        return None
    reply = _fit(state, objection)
    state['stage'] = ('alternative' if reply.endswith('instead?') else 'budget' if objection
                      else 'apply' if state.get('staff') else 'staff')
    return reply, state

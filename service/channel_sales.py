"""Consultative WhatsApp and phone turns over the current tenant's public evidence."""
import re


CHANNELS = {'whatsapp', 'phone'}

# These questions are the entire utterance, never a prefix accepted on model prose.
PHONE_QUESTIONS = (
    'What would you like it to do for you?',
    'What matters most to you?',
    'What budget would you like to stay within?',
    'When do you need it?',
    'Which location works best for you?',
    'Which service are you interested in?',
    'Which option did you have in mind?',
    'How many people is it for?',
    'Which model do you have?',
)

SALES_GUIDANCE = (
    "Act as a sales adviser. Read the customer's last message as part of this exchange. "
    "Answer their question first. If they describe a problem, show how one specific, "
    "verified feature would help with their situation. Give a reason to choose it. "
    "On a price objection, check a cheaper suitable option and explain the trade-off "
    "or ask what they can be flexible on. Check lower_priced_candidates against the actual need, "
    "since items in the same category may do different jobs. Never invent savings or urgency. "
    "When they're ready, give the simplest approved next step. A question about cost "
    "is not consent. Don't pitch during support, after a decline, or on a simple fact lookup. "
    "Never restart discovery, repeat an answered question or end with generic offers of help. "
    "Treat sales_focus as a suggestion only, never evidence or approval. "
)


def guidance(channel):
    if channel == 'phone':
        return (SALES_GUIDANCE + "Speak directly to the caller. Lead with the answer, then one useful detail. "
                "Aim for one or two short sentences, usually under 30 words. Keep essential conditions. "
                "Use contractions, no headings or lists. Don't repeat the question or narrate a lookup. "
                "For follow-ups, give just the new detail. Ask at most one question. "
                "For English sales discovery with just one missing detail, use kind clarification, "
                "intent discover, next_action ask_clarification and one relevant exact question "
                "from this set when it fits. Use no links. " + ' '.join(PHONE_QUESTIONS))
    return SALES_GUIDANCE + (
        "Match the customer's language and pace. Prefer one or two short mobile paragraphs. "
        "Only list options when a comparison helps. Ask at most one question that changes the choice. ")


def phone_discovery(text, agent):
    """Only a validated non-transactional question can continue an automatic call."""
    return (text in PHONE_QUESTIONS and agent.get('_response_kind') == 'clarification'
            and agent.get('intent') == 'discover' and agent.get('next_action') == 'ask_clarification'
            and not agent.get('navigation_ids') and not agent.get('requested_action'))


_OBJECTION = re.compile(
    r"\b(?:too (?:much|expensive|pricey|steep|high)|costs? too much|over (?:my |our )?budget|"
    r"can['’]?t afford|cheaper|less expensive|out of (?:my|our) price range|worth (?:it|the price))\b", re.I)
_SUPPORT = re.compile(r'\b(?:complain\w*|refund\w*|cancel\w*|account|password|login|privacy|'
                      r'wrong|broken|failed|policy|warranty|human|speak to|stop|no thanks)\b', re.I)
_READY = re.compile(r"\b(?:what(?:'s| is) next|next steps?|go ahead|sign me up|get started|"
                    r"ready to (?:buy|book|order)|how (?:can|do) (?:i|we) (?:buy|book|order|start))\b", re.I)
_CHOICE = re.compile(r"\b(?:which|recommend\w*|suggest\w*|prefer|best|pick|choose|better|fit|suit\w*)\b", re.I)
_NEED = re.compile(r"\b(?:i|we) (?:run|own|need|want|manage|have|miss|struggle|am looking)\b", re.I)


def sales_focus(question, previous):
    if (_SUPPORT.search(question) or previous.get('qualification_declined')
            or previous.get('qualification_paused')):
        return 'answer_without_selling'
    if _OBJECTION.search(question):
        return 'check_lower_cost_fit_and_tradeoff'
    if _READY.search(question):
        return 'explain_one_approved_next_step'
    if _CHOICE.search(question):
        return 'recommend_against_stated_needs'
    if _NEED.search(question) or previous.get('next_action') == 'ask_clarification':
        return 'connect_one_supported_benefit_to_need'
    return 'answer_directly'


def describes_problem(text, previous):
    """Let the assistant address a business problem before listing subscription tiers."""
    if sales_focus(text, previous) == 'answer_without_selling' or re.search(
            r'\b(?:bill\w*|payment\w*|charge\w*|invoice\w*|credit\w*|price\w*|cost\w*|refund\w*|'
            r'subscription\w*|setup|codes?|discount\w*|plan\w*|book\w*|quote\w*|apply|sign up)\b', text, re.I):
        return False
    return bool(re.search(r"\b(?:miss(?:ing)?|los(?:e|ing)|struggl\w*|overwhelm\w*|too busy|"
                          r"can['’]?t keep up|after hours|out of hours)\b", text, re.I)
                and re.search(r'\b(?:whats\s*app|messages?|calls?|emails?|enquiries)\b', text, re.I))


def continues_sale(question, previous, history):
    """Short objections and next-step requests often lack a product noun."""
    if not history or _SUPPORT.search(question) or len(question.split()) > 14:
        return False
    return bool(_OBJECTION.search(question) or _READY.search(question)
                or (_CHOICE.search(question) and previous.get('stage') in {'discover', 'qualify', 'recommend'})
                or re.fullmatch(r'(?:and )?(?:how much|price|cost|why|what for|any alternatives|what else)[?.!]*',
                                question.strip(), re.I))


# Retrieve customer words only. A later mention supersedes the older one even
# when the correction is already in recent history or has been retired.
_CONSTRAINTS = (
    re.compile(r'\b(?:budget|afford|spend|maximum|up to|under|less than)\b.{0,25}(?:\d|[£$€])', re.I),
    re.compile(r'\b(?:i|we) (?:run|own|manage|operate)\b', re.I),
    re.compile(r'\b(?:by|before|for|on) (?:next |this )?(?:week\w*|month|tomorrow|today|'
               r'monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b', re.I),
    re.compile(r'\b\d+ (?:staff|people|guests|locations|users|employees|adults|children)\b', re.I),
)


def prior_constraints(rows, question, history, previous):
    """Recover at most two older needs on relevant sales turns, within the existing fact cap."""
    from service.grounded_conversation import _requirement
    from service.sales_agent import SalesAgentPolicy

    if not isinstance(rows, list) or _SUPPORT.search(question):
        return []
    if not (continues_sale(question, previous, history) or _CHOICE.search(question)):
        return []
    retired = previous.get('retired_requirements') or []
    recent = [row['content'] for row in history if row.get('role') == 'user']
    known = [question, *recent, *(previous.get('requirements') or [])]
    seen = {i for i, pattern in enumerate(_CONSTRAINTS) if any(pattern.search(text) for text in known)}
    chosen, remaining = [], 512
    for row in reversed(rows[-32:]):
        if not _requirement(row):
            continue
        if re.search(r'\b(?:start over|forget (?:that|everything|my requirements)|new (?:topic|request))\b', row, re.I):
            break
        kinds = {i for i, pattern in enumerate(_CONSTRAINTS) if pattern.search(row)}
        cost = len(row.encode('utf-8'))
        if (cost <= remaining and kinds and kinds.isdisjoint(seen)
                and not SalesAgentPolicy._retired_evidence(row, retired)):
            chosen.append(row)
            remaining -= cost
        seen.update(kinds)
        if len(chosen) == 2:
            break
    return chosen[::-1]


def listed_price(item):
    """A current listed price, never a quote, unavailable variant or hidden item."""
    import math

    return (isinstance(item, dict) and item.get('public') is not False and item.get('active') is not False
            and item.get('in_stock') is True and item.get('stock_quantity') != 0
            and item.get('price_type') in (None, '', 'fixed') and item.get('pricing_mode') in (None, '', 'fixed')
            and type(item.get('price')) in (int, float) and math.isfinite(item['price'])
            and 0 <= item['price'] <= 1_000_000_000 and isinstance(item.get('name'), str)
            and bool(item['name'].strip()))


def catalogue_choice(runtime, question, session):
    """Resolve spoken ordinals against the actual shortlist, then re-read the SKU."""
    from service.grounded_conversation import _option_number

    previous = session.get('sales_agent') or {}
    ids = previous.get('last_offering_ids') or []
    if not runtime.catalog or not isinstance(ids, list):
        return None
    choice = _option_number(question)
    spoken = re.fullmatch(r'(?:option|number) (one|two|three)[.!]?', question.strip(), re.I)
    if spoken:
        choice = ('one', 'two', 'three').index(spoken[1].casefold()) + 1
    if choice:
        if choice > len(ids) or previous.get('next_action') == 'ask_clarification' or previous.get('qualification_pending'):
            return None
        key = ids[choice - 1]
    elif re.fullmatch(r"(?:and )?(?:how much(?: is (?:that|it|this)| would that be)?|"
                      r"what(?:'s| is) (?:the|its) price|what does (?:it|that) cost)[?.!]*",
                      question.strip(), re.I):
        if session.get('last_intent') == 'price_check' and isinstance(session.get('last_sku'), str):
            key = 'product:' + session['last_sku']
        else:
            key = previous.get('selected_offering_id')
            if key is None and len(ids) == 1 and previous.get('stage') == 'recommend':
                key = ids[0]
            if key not in ids:
                return None
    else:
        return None
    if not isinstance(key, str) or not key.startswith('product:'):
        return None
    item = runtime.catalog.get_item_by_sku(key[len('product:'):])
    if not listed_price(item) or 'product:' + str(item.get('sku')) != key:
        return None
    text = runtime.renderer._format_item_line(item, runtime._catalog_currency())
    return text, item['sku'], bool(choice)


def lower_cost_options(catalog, reference):
    """Supply comparable current alternatives to the model without assuming suitability."""
    if not listed_price(reference) or not reference.get('_category_id') or not reference.get('unit'):
        return []
    matches = [row for row in catalog.list_all_items()
               if listed_price(row) and row.get('_category_id') == reference['_category_id']
               and row.get('sku') != reference.get('sku') and row.get('unit') == reference.get('unit')
               and 0 < row['price'] < reference['price']]
    # Include the lowest price and alternatives with the most shared product tags.
    if not matches:
        return []
    tags = set(reference.get('tags') or [])
    matches.sort(key=lambda row: (-len(tags.intersection(row.get('tags') or [])), row['price']))
    cheapest = min(matches, key=lambda row: row['price'])
    return [cheapest, *(item for item in matches[:3] if item is not cheapest)][:3]

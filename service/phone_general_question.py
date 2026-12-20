"""Phone: tell a general policy question from a request about one caller's account."""
import re

# Whole-utterance match only. Anything personal, imperative or compound falls through to the team.
_GENERAL = re.compile(
    r"(?:(?:what(?:'s| is)) (?:your|the) (?:refund|returns?|cancellation) policy"
    r"|(?:do|does) (?:you|the (?:business|shop|company|team)) (?:do|offer|give|provide|have) "
    r"(?:any |free |no[- ]obligation )*(?:quotes?|estimates?|refunds?|invoices?))",
    re.I)


def is_general_policy_question(text):
    value = re.sub(r"[’]", "'", text).strip().rstrip('?.!').strip()
    value = re.sub(r"^(?:and |also |sorry,? |so )", '', value, flags=re.I)
    value = re.sub(r"(?: please)$", '', value, flags=re.I)
    return bool(_GENERAL.fullmatch(value))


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
    from service.channel_sales import listed_price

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
    if not listed_price(item) or not any(str(item.get(key)).casefold() in {'service', 'services'}
                                           for key in ('_category_id', '_category_name')):
        return None
    return item

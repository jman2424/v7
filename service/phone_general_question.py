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
    """Only a complete, unique service name can establish a spoken price."""
    import math

    text = ' '.join(question.casefold().split()).rstrip('?.!')
    match = re.fullmatch(r'(?:how much is|price (?:of|for)|what is the price of) (.+)', text)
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
    price = item.get('price')
    if (not any(str(item.get(key)).casefold() in {'service', 'services'}
                for key in ('_category_id', '_category_name'))
            or item.get('in_stock') is not True or type(price) not in (int, float)
            or not math.isfinite(price) or price < 0):
        return None
    return runtime.renderer._format_item_line(item, runtime._catalog_currency())

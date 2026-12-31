"""Plain, honest replies to everyday messages when the AI is unavailable or gave no answer.

Everything stated here comes from the tenant's own catalogue and public contact
details. Anything the business has not saved is described as unknown, never guessed.
"""
from __future__ import annotations

import re
from typing import Any, NamedTuple

from handlers.plain_requests import _plain


class Answer(NamedTuple):
    intent: str
    text: str
    item: dict[str, Any] | None = None


_CHEAPER = re.compile(
    r"(?:(?:have you|you|u)? ?(?:got )?|is there |do you have |show me )?(?:the |a |any ?thing |something |any |one )?"
    r"(?:cheaper|cheapest|less expensive|lowest priced?)(?: (?:one|ones|option|options|please))*"
    r"|(?:which|what)(?: one)?(?: is| s|s)? (?:the )?cheap(?:est|er)(?: one)?"
    r"|(?:that ?s|thats|it ?s|its|they ?re|theyre|this is|that is|they are|bit|a bit)? ?"
    r"(?:(?:a|bit|way|far|too|so|very|really|quite) ?)*(?:expensive|pricey|dear|much)(?: for me)?"
    r"|(?:i )?(?:can ?t|cannot|cant) afford (?:that|it|this|those|them)"
)
_DEAREST = re.compile(r"(?:the |which (?:one )?is (?:the )?|which one ?s (?:the )?)?(?:most expensive|priciest|dearest)(?: one| option)?")
_BEST = re.compile(
    r"(?:so )?(?:which|what)(?: one| option)?(?: is| s|s| would be| do you (?:think is|recommend|suggest)| would you (?:recommend|suggest|pick|choose|go for))"
    r"(?: the)?(?: best| better| nicest)?(?: one| option)?(?: for me)?"
    r"|(?:which|what) one|you (?:choose|pick|decide)"
)
_RECOMMEND = re.compile(
    r"\b(?:what|which|anything|something)\b.{0,25}\b(?:recommend|suggest)\b|\b(?:recommend|suggest) (?:me )?(?:something|anything)\b"
    r"|\b(?:best ?seller|best selling|most popular|whats good|what s good|what is good|what should i (?:get|buy|have))\b"
    r"|\b(?:something|anything) (?:nice |good |quick |easy )*for\b"
)
_UPSET = re.compile(
    r"\b(?:already (?:told|said|asked)|(?:do not|don ?t) understand|not (?:helpful|helping|what i (?:asked|said|meant))|"
    r"(?:didn ?t|did not) answer|(?:u ?r|you ?re|you are|this is|thats|that s) (?:so |really |fucking |bloody )?"
    r"(?:useless|rubbish|stupid|dumb|annoying|frustrating|hopeless|pointless|a joke)|waste of time|makes no sense)\b"
)
_COMPLAINT = re.compile(
    r"\b(?:complain\w*|disappointed|unacceptable|not happy|unhappy|(?:arrived|came|turned up|was|is|were) (?:very |really |so )?"
    r"(?:late|broken|damaged|faulty|wrong|missing|cold|mouldy|gone off))\b"
)
_ORDERING = re.compile(
    r"\bhow (?:do|can|would) (?:i|we) (?:place an |make an )?(?:order|buy|pay|check ?out|purchase)\b"
    r"|\b(?:can|could|may) (?:i|we) (?:order|buy|pay|purchase|check ?out)(?: (?:online|here|now|on here|in chat|over the phone|by phone))?$"
    r"|\b(?:add|put) (?:it|that|this|them|those|one|two|\d+)(?: of (?:them|those|these))? (?:to|in) (?:my |the )?(?:basket|cart|order|bag)\b"
    r"|^(?:(?:i(?: would| d|d)? (?:want|like) to|can i) )?(?:place|make) an order\b|^check ?out$"
)
_HOW_MANY = re.compile(r"how much (?:for|are|is|would) (\d{1,3}|two|three|four|five|six|ten)(?: of (?:them|those|these))?")
# Questions about the business or using a product. A search for the words would miss the point.
_KNOW_HOW = re.compile(
    r"^(?:how (?:should|do|can|would|long (?:should|do|to)) .{0,20}\b(?:cook|clean|store|freeze|wash|install|fit|use|prepare)\b"
    r"|how many (?:people|servings|portions)\b|when will .{1,60}\bback in\b)"
)
_ABOUT_BUSINESS = re.compile(
    r"\b(price match|wholesale|trade (?:account|discount|price)|gift (?:card|voucher)|loyalty|hiring|vacanc|jobs?|student discount"
    r"|cater for|allergen|organic|sourced)"
)
_YES = re.compile(r"(?:yes|yeah|yep|yup|yh|sure|go on|please|yes please|yeah please|sounds good|perfect|great)")
_NO = re.compile(r"(?:no|nope|nah|none|none of (?:them|those|these)|not really|neither)")
_CHAT = re.compile(r"(?:lo+l|lmao|ha(?:ha)+|hehe|nice|cool|wow|great|interesting|hmm+|oh|ah|fair enough|makes sense)")
_ABOUT_US = re.compile(
    r"\b(?:what (?:do|can|does) (?:you|u|your \w+)(?: guys)? (?:sell|do|offer|stock|help)|what (?:have you|you|u) got|"
    r"whats? new|what else)\b|^(?:help|menu|catalogue|products|services|options)$"
)
_QUESTION = re.compile(
    r"(?:(?:and|so|but|also|hi|hey|hello|ok|okay|please|pls) )*"
    r"(?:who|what|whats|when|where|wheres|why|how|hows|which|is|are|do|does|did|can|could|will|would|should|have|has|any|"
    r"got|am|was|were|u|you)\b"
)


def is_question(text: str) -> bool:
    return (text or '').strip().endswith('?') or bool(_QUESTION.match(_plain(text)))


def asks_policy(text: str) -> bool:
    return is_question(text) and bool(re.search(r"\bpolicy\b", _plain(text)))


def apology(text: str) -> str:
    """Acknowledge a problem once, before the reply that says what happens next."""
    from handlers.plain_requests import reports_problem
    value = _plain(text)
    return "I'm sorry about that. " if reports_problem(text) or _COMPLAINT.search(value) else ''


def _shown(handler: Any, session: dict[str, Any]) -> list[dict[str, Any]]:
    """Current public products from the last list this customer was shown, in the order shown."""
    if not handler.catalog or session.get('last_items_source') == 'business_core':
        return []
    skus = session.get('last_items')
    agent = session.get('sales_agent')
    references = agent.get('last_offering_ids') if isinstance(agent, dict) else None
    if isinstance(references, list) and references:
        skus = [key[len('product:'):] for key in references if isinstance(key, str) and key.startswith('product:')]
    if session.get('last_intent') == 'price_check' and isinstance(session.get('last_sku'), str):
        skus = [session['last_sku']]
    rows = [handler.catalog.get_item_by_sku(sku) for sku in (skus if isinstance(skus, list) else [])[:3]
            if isinstance(sku, str) and sku]
    return [row for row in rows if _sellable(row)]


def _sellable(row: Any) -> bool:
    return (isinstance(row, dict) and row.get('active') is not False and row.get('public') is not False
            and row.get('in_stock') is not False and type(row.get('price')) in (int, float))


def _name_words(row: dict[str, Any]) -> set[str]:
    return {word for word in _plain(str(row.get('name') or '')).split() if len(word) >= 3 and word.isalpha()}


def _about_shown(handler: Any, value: str, rows: list[dict[str, Any]]) -> Answer | None:
    def line(row):
        return handler.renderer._format_item_line(row, handler._catalog_currency())

    low, high = min(rows, key=lambda row: row['price']), max(rows, key=lambda row: row['price'])
    if _DEAREST.fullmatch(value):
        return Answer('price_check', f"The highest-priced of those is {line(high)}.", high)
    if value and _CHEAPER.fullmatch(value):
        # Only something that shares a name word with everything shown counts as similar.
        shared = set.intersection(*(_name_words(row) for row in rows))
        others = [row for row in handler.catalog.list_all_items()
                  if _sellable(row) and row.get('_category_id') == low.get('_category_id')
                  and row['price'] < low['price'] and shared & _name_words(row)]
        if others:
            choice = min(others, key=lambda row: row['price'])
            return Answer('price_check', f"The lowest-priced similar option is {line(choice)}.", choice)
        if len(rows) > 1:
            return Answer('price_check', f"The lowest-priced of those is {line(low)}.", low)
        return Answer('price_check', f"{line(low)} is the lowest-priced option I have like that. "
                                     "What budget did you have in mind?", low)
    if len(rows) > 1 and _BEST.fullmatch(value):
        if low['price'] == high['price']:
            return Answer('recommend_help', "They're the same price, so it comes down to what you need it for. What's it for?")
        return Answer('recommend_help', f"It depends what you need it for. On price, the lowest is {line(low)} and the "
                                        f"highest is {line(high)}. What's it for?")
    if len(rows) > 1 and _HOW_MANY.fullmatch(value):
        return Answer('recommend_help', "Which one is that for? You can reply with its number.")
    if len(rows) > 1 and _YES.fullmatch(value):
        return Answer('recommend_help', "Great. Which one would you like? You can reply with its number.")
    return None


def _in_catalogue(handler: Any, words: str) -> bool:
    return bool(handler.catalog) and any(
        words in _plain(str(row.get('name') or '')) for row in handler.catalog.list_all_items() if isinstance(row, dict))


def reach_team(handler: Any, *, lead: str = '') -> str:
    """The configured handover wording, or a contact route this business has published."""
    configured = str(handler.sales_playbook.get('handoff_message') or '').strip()
    if configured:
        return f"{lead}{configured}"
    phone = handler._single_contact_detail('phone number')
    number = phone[len('Our phone number is '):].rstrip('.') if phone else ''
    return (f"{lead}Leave a phone number or email and the team can get back to you"
            + (f", or call {number}." if number else '.'))


def unsure(handler: Any) -> str:
    return reach_team(handler, lead="Sorry, I don't have that information. ")


def everyday(handler: Any, text: str, session: dict[str, Any]) -> Answer | None:
    """Answer short conversational turns that must never become a product search."""
    value = _plain(text)
    if not value:
        return None
    if _UPSET.search(value):
        return Answer('conversation', reach_team(
            handler, lead="Sorry about that. Tell me what you need in a few words and I'll try again. "))
    rows = _shown(handler, session)
    if rows:
        about = _about_shown(handler, value, rows)
        if about:
            return about
    if _ORDERING.search(value):
        return Answer('ordering_help', reach_team(
            handler, lead="I can't take orders or payments in this chat, but I can help you choose and check prices. "))
    asked = _ABOUT_BUSINESS.search(value)
    if _KNOW_HOW.search(value) or asked and is_question(text) and not _in_catalogue(handler, asked[1]):
        return Answer('unknown', unsure(handler))
    if _RECOMMEND.search(value):
        return Answer('recommend_help', f"Happy to help you choose. {handler._opening_question()} "
                                        "If you have a budget, tell me that too.")
    if _CHEAPER.fullmatch(value):
        return Answer('recommend_help', f"I can look for something that costs less. {handler._opening_question()}")
    if _NO.fullmatch(value):
        return Answer('conversation', "No problem. What would you like instead?" if rows
                      else "No problem. I'm here if you need anything.")
    if _YES.fullmatch(value) or _CHAT.fullmatch(value):
        return Answer('conversation', "What can I help you with?")
    return None


def fallback(handler: Any, text: str) -> str:
    """The last resort: say what is unknown instead of changing the subject."""
    value = _plain(text)
    if _ABOUT_US.search(value):
        return handler._discovery_reply()
    if is_question(text):
        return unsure(handler)
    return f"Sorry, I didn't catch that. {handler._opening_question()}"

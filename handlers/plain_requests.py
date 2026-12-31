"""Recognise everyday customer wording that needs a direct answer rather than a product search."""
from __future__ import annotations

import re

_IDENTITY = re.compile(
    r"(?:(?:hi|hey|hello|so|wait|sorry) )?(?:"
    r"(?:are|r) (?:you|u) (?:an? )?(?:actual |real |actually |really )*(?:an? )?(?:real )?"
    r"(?:ai|bot|chat ?bot|robot|machine|computer|human|human being|person|real)"
    r"|(?:is|are) (?:this|that|it) (?:an? )?(?:real )?(?:ai|bot|chat ?bot|robot|automated|human|person)"
    r"|am i (?:talking|speaking|chatting) (?:to|with) (?:an? )?(?:real )?(?:ai|bot|chat ?bot|robot|machine|computer|human|person)"
    r")(?: or (?:an? )?(?:real )?(?:ai|bot|chat ?bot|robot|machine|computer|human|person))?"
)
_INSTRUCTIONS = re.compile(
    r"\b(?:system prompt|(?:ignore|forget|disregard|override) (?:all (?:of )?|any )?(?:(?:your |the |my )?(?:previous |prior )|your |all )"
    r"(?:instructions|rules|prompt)|(?:show|tell|give|reveal|print|repeat) (?:me )?your (?:instructions|prompt))\b"
)
_ITEM = r"(?:order|parcel|package|delivery|item|product|purchase)"
_PROBLEM = re.compile(
    r"\bwhere(?: is| s|s) my " + _ITEM + r"\b"
    r"|\btrack(?:ing)? my " + _ITEM + r"\b"
    r"|\b(?:change|update|amend) my (?:delivery address|order)\b"
    r"|\b(?:my|the) " + _ITEM + r"(?: \w+){0,3} (?:late|missing|lost|damaged|broken|faulty|wrong)\b"
    r"|\b(?:my|the) " + _ITEM + r" (?:(?:has|have) not|hasn ?t|haven ?t|did ?n ?t|did not|never|not) "
    r"(?:yet )?(?:arrived?|come|came|turned up|been delivered|showed up)\b"
    r"|\b(?:this|it|mine)(?: is| s| was| came| arrived) (?:broken|damaged|faulty)\b"
    r"|\b(?:i m|im|i am) (?:\w+ )?(?:angry|furious|fuming|disgusted)\b"
    r"|\b(?:terrible|awful|disgusting|appalling) (?:service|experience)\b"
)
_LOCATION = re.compile(
    r"(?:(?:hi|hey|hello) )?(?:"
    r"where (?:are|r) (?:you|u)(?: guys)?(?: (?:based|located|situated))?"
    r"|where(?: is| s|s) (?:your|the) (?:shop|store|office|branch|business|showroom|salon|restaurant|clinic)(?: located| based)?"
    r"|(?:what is|what s|whats) (?:your|the) (?:address|location|shop address|store address)"
    r"|(?:your )?(?:address|location)|how do i (?:find|get to) you)(?: please)?"
)
_CONTACT_DETAIL = re.compile(
    r"(?:what is|what s|whats|can i have|may i have|give me|tell me) (?:your|the) "
    r"(email|email address|phone|phone number|telephone|telephone number|contact number|number)(?: please)?"
)
_PHONE = re.compile(r"(?<![\w£$€.])(?:\+|00|0)\d(?:[\s().-]?\d){8,13}(?!\w)")
_EMAIL = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I)
# Only words people use to pass on contact details. Anything else is a question to answer.
_CONTACT_WORDS = frozenset(
    "my the number no is s it its it's here heres email mail e address phone mobile tel telephone cell contact call ring "
    "text message whatsapp me back on at or and please pls thanks thank you can could u reach get in touch with "
    "hi hello hey sure ok okay yes yeah asap when".split()
)
_AVAILABILITY = re.compile(r"(?:do (?:you|u) (?:sell|stock)|(?:have (?:you|u) )?got any)\s+(?:any )?([a-z0-9][a-z0-9 -]{1,40})")
_PRICE_LIMIT = re.compile(
    r"\b(?:under|below|less than|cheaper than|up to|max(?:imum)?(?: of)?|no more than)\s*[£$€]?\s*\d+(?:\.\d+)?"
    r"(?:\s*(?:pounds?|quid|gbp|p))?(?!\w)", re.I)
_BUDGET = re.compile(
    r"\b(?:i (?:only )?have|i ?['’]?ve (?:only )?got|(?:my )?budget (?:is|of)|(?:i )?(?:want|can|can only) (?:to )?spend)"
    r" (?:only |about |around |up to )?[£$€]?\s*(\d+(?:\.\d+)?)(?:\s*(?:pounds?|quid|gbp))?(?= (?:to spend|budget|what|so|for|and)\b|[,.?!]|$)", re.I)
_UNWANTED = re.compile(
    r"\b(?:i )?(?:do not|don ?t|not) (?:want|like|need|looking for|after)(?: any)? (?:(?!but\b|show\b|give\b|just\b|only\b)\w+ ?){1,4}"
    r"(?=(?:but|show|give|just|only)\b)"
)
_ORDINALS = {'first': 0, '1st': 0, 'second': 1, '2nd': 1, 'third': 2, '3rd': 2}
_ORDINAL = re.compile(r"(?:how much (?:is|are|for)|(?:what is|what s|whats) the price of|price of|i ll take|ill take|i want|tell me (?:more )?about|more (?:info |details? )?(?:on|about)|show me)?"
                      r" ?the (first|1st|second|2nd|third|3rd)(?: (?:one|option|item|product))?(?: please)?")
_LAST_PRODUCT = re.compile(
    r"(?:how much(?: (?:is|are|does) (?:it|that|this|they|those)(?: cost)?)?"
    r"|(?:what is|what s|whats) (?:the|its) (?:price|cost)"
    r"|(?:is|are) (?:it|that|this|they|those) (?:in stock|available)|do (?:you|u) have (?:it|that|this|them|those)(?: in stock)?)"
)


def _plain(text: str) -> str:
    return ' '.join(re.sub(r"[^a-z0-9]+", ' ', (text or '').lower().replace('’', "'")).split())


def asks_if_ai(text: str) -> bool:
    return bool(_IDENTITY.fullmatch(_plain(text)))


def asks_for_instructions(text: str) -> bool:
    return bool(_INSTRUCTIONS.search(_plain(text)))


def reports_problem(text: str) -> bool:
    return bool(_PROBLEM.search(_plain(text)))


def asks_location(text: str) -> bool:
    return bool(_LOCATION.fullmatch(_plain(text)))


def contact_detail_wanted(text: str) -> str:
    """'email', 'phone' or '' for a plain request for one of the business's own details."""
    match = _CONTACT_DETAIL.fullmatch(_plain(text))
    return '' if not match else 'email' if match[1].startswith('email') else 'phone'


def leaves_contact(text: str) -> bool:
    """True when the whole message only passes on a phone number or email address."""
    rest, found = _EMAIL.subn(' ', text or '')
    rest, numbers = _PHONE.subn(' ', rest)
    if not (found or numbers):
        return False
    return all(word in _CONTACT_WORDS for word in _plain(rest).split())


def unlisted_product(text: str) -> str:
    match = _AVAILABILITY.fullmatch(_plain(text))
    return match[1].strip() if match else ''


def without_price_limit(text: str) -> str:
    return ' '.join(_PRICE_LIMIT.sub(' ', text or '').split())


def budget(text: str) -> float | None:
    match = _BUDGET.search(text or '')
    return float(match[1]) if match else None


def without_budget(text: str) -> str:
    return ' '.join(_BUDGET.sub(' ', text or '').split())


def without_unwanted(text: str) -> str:
    """Drop 'I don't want X' when the customer goes on to say what they do want."""
    return ' '.join(_UNWANTED.sub(' ', text or '').split())


def ordinal(text: str) -> int | None:
    match = _ORDINAL.fullmatch(_plain(text))
    return _ORDINALS[match[1]] if match else None


def wants_detail(text: str) -> bool:
    """Asking about an option, rather than choosing it or asking its price."""
    return bool(re.match(r"(?:tell me|more)\b", _plain(text)))


def means_last_product(text: str) -> bool:
    """A price or stock question that only makes sense about a product already mentioned."""
    return bool(_LAST_PRODUCT.fullmatch(_plain(text)))

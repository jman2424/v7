"""Recognise everyday spoken replies ("no thanks", "sorry?") that need no business answer or AI."""
import re

_THANKS = r"(?:thanks?(?: you)?|cheers|ta)(?: (?:a lot|a million|ever so much|(?:very|so) much|again|for (?:that|your (?:help|time))))?"
_FINE = r"(?:ok(?:ay)?|alright|all right|right|great|perfect|brilliant|lovely|excellent|cool|fine|good|got it|understood|i see|that'?s (?:great|fine|perfect|brilliant|lovely|good))"
_DONE = (r"(?:that'?s (?:it|all|everything)|that is (?:it|all|everything)|that(?:'ll| will) be all|nothing(?: else)?|"
         r"not (?:today|now|right now)|i'?m (?:good|fine|ok(?:ay)?|all (?:good|set))|i think (?:that'?s (?:it|all)|i'?m good)|all good)"
         r"(?: for (?:now|today))?")
_NO = r"(?:no|nope|nah)"

_KINDS = (
    ('repeat', re.compile(
        r"(?:sorry|pardon(?: me)?|excuse me|what|what was that|come again|i beg your pardon|"
        r"(?:sorry )?(?:what did you say|(?:can|could) you say that again|say that again|"
        r"i (?:didn'?t|did not) (?:catch|hear|get) (?:that|you)|i missed that))(?: please)?")),
    ('no', re.compile(_NO)),
    ('finished', re.compile(rf"(?:{_FINE} )?(?:(?:{_NO} )?{_DONE}(?: {_THANKS})?|{_NO} {_THANKS}(?: {_DONE})?)")),
    ('thanks', re.compile(rf"(?:{_FINE} ){{0,2}}{_THANKS}(?: {_FINE})?")),
    ('okay', re.compile(rf"{_FINE}(?: {_FINE})?")),
    ('yes', re.compile(r"(?:yes|yeah|yep|yes please|yeah please|i do|yes i do|actually yes)")),
    ('how_are_you', re.compile(r"(?:(?:hi|hello|hey) )?how(?: are|'?re) you(?: doing)?(?: today)?")),
    ('is_ai', re.compile(r"(?:are you|is this|am i (?:talking|speaking) to) (?:an? )?"
                         r"(?:robot|bot|ai|machine|computer|real person|human|real human|person)")),
)


def courtesy(text: str) -> str | None:
    """Name the everyday phrase that makes up the whole of what was said, or None."""
    if len(text) > 80:
        return None
    words = ' '.join(re.sub(r"[^\w']+", ' ', text.casefold().replace('’', "'")).split())
    return next((kind for kind, phrase in _KINDS if phrase.fullmatch(words)), None)


def response(kind: str | None, *, asked: bool, asks: bool, thanked: bool) -> str | None:
    """Choose the fixed line to speak, 'goodbye' to close, or None to answer normally.

    asked: the caller was just invited to ask something else. asks: V7's last answer ended with
    its own question, so "yes", "no" and "okay" answer that question and need its context.
    thanked: this caller already had a courtesy line since the last answer.
    """
    if kind in {'how_are_you', 'is_ai'}:
        return kind
    if asks:
        return {'finished': 'no_problem', 'thanks': 'welcome'}.get(kind or '')
    if kind == 'finished' or kind == 'no' and asked or kind == 'thanks' and thanked:
        return 'goodbye'
    if kind == 'yes':
        return 'go_ahead' if asked else None
    return {'no': 'no_problem', 'thanks': 'welcome', 'okay': 'okay'}.get(kind or '')

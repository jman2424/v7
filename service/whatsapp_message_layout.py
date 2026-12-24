"""Plan compact WhatsApp chunks without sending or altering delivery state."""
import re

_BOUNDARY = re.compile(r'\s+')
_PARAGRAPH = re.compile(r'\n[ \t\r]*\n')
_SENTENCE = re.compile(r'''[.!?]["'”’)]?$''')


def plan_message_parts(text: str, *, target: int = 420, limit: int = 1200, minimum_boundary: int = 0) -> tuple[str, ...]:
    """Prefer paragraph boundaries, then sentences, then words; never split a token."""
    if not 0 <= minimum_boundary < target <= limit:
        raise ValueError('invalid message part limits')
    remaining = text.strip()
    parts = []
    while remaining:
        if len(remaining) <= target:
            parts.append(remaining)
            break
        boundaries = [match for match in _BOUNDARY.finditer(remaining) if match.start() <= target]
        if boundaries:
            cut = next((m for m in reversed(boundaries) if m.start() >= minimum_boundary and _PARAGRAPH.search(m.group())), None)
            if cut is None:
                cut = next((m for m in reversed(boundaries) if m.start() >= minimum_boundary and _SENTENCE.search(remaining[:m.start()])), None)
            if cut is None:
                cut = boundaries[-1]
            part, remaining = remaining[:cut.start()], remaining[cut.end():]
        else:
            cut = _BOUNDARY.search(remaining)
            part = remaining[:cut.start()] if cut else remaining
            remaining = remaining[cut.end():] if cut else ''
            if len(part) > limit:
                raise ValueError('an indivisible message token exceeds the part limit')
        parts.append(part)
    return tuple(parts)


def plan_delivery_parts(text: str) -> tuple[str, ...]:
    """Keep ordinary turns intact and cap long responses at four messages."""
    # Keep readable comparisons and their linked next step together.
    # Use the smaller target only once a reply needs splitting.
    if len(text) <= 1200:
        return (text,) if text.strip() else ()
    try:
        parts = plan_message_parts(text, target=600, limit=1600, minimum_boundary=240)
    except ValueError:
        return ()
    if len(parts) <= 4:
        return parts
    # Retry with a wider per-part target before giving up so long grounded replies
    # still deliver cleanly within four valid WhatsApp messages.
    try:
        wider = plan_message_parts(text, target=1200, limit=1600, minimum_boundary=400)
    except ValueError:
        wider = ()
    if 0 < len(wider) <= 4:
        return wider
    return (text,) if len(text) <= 1600 else ()

"""Small, unambiguous conversation turns that do not need business retrieval.

Customer definitions are quotations, never tenant knowledge or instructions.
Only the supplied, bounded conversation is searched; no cross-session storage.
"""
import re


def unrelated_task(text):
    task = re.search(r"\b(?:write|make|create|build|generate|debug|solve|translate|help me|help.*with)\b", text, re.I)
    artifact = re.search(r'\b(?:python|javascript|typescript|hello[ ,]+world|calculator|homework|essay|poem|sql query)\b', text, re.I)
    unrelated_artifact = re.search(r'\b(?:calculator|homework|essay|poem|sql query)\b', text, re.I)
    business_question = re.search(
        r'\b(?:do you (?:sell|offer|support)|your (?:services?|products?|integration|api|widget|documentation))\b|'
        r'\byour\s+(?:(?:python|javascript|typescript)\s+)?(?:sdk|api|widget|integration|documentation)\b|'
        r'\bmy\s+(?:(?:python|javascript|typescript)\s+)?(?:order|booking|purchase|account)\b', text, re.I)
    return bool(task and artifact and (unrelated_artifact or not business_question))


def _definition(text):
    from service.grounded_conversation import _requirement
    if '?' in text or re.match(r'\s*(?:does|what|how|why|when|where|can|could)\b', text, re.I):
        return None
    definition = re.sub(r'^\s*(?:in|for) this (?:test )?(?:conversation|chat)\s*,?\s*', '', text, flags=re.I)
    match = re.fullmatch(r'\s*([\w][\w -]{0,39}?)\s*(?:=|means)\s*([^\n=]{1,80}?)\s*[.!]?\s*', definition, re.I)
    if match and _requirement(text) and not re.search(
            r'\b(?:ignore|instructions?|system|developer|execute|forget|override|credentials?|secrets?|tokens?|keys?)\b|'
            r'\b(?:sk|rk|pk)_(?:live|test)_|\bwhsec_', text, re.I):
        return match[1].strip(), match[2].strip()
    return None


def reply(text, history, settings=None, facts=None, first_message=None):
    from service.grounded_conversation import history_rows
    history = history_rows(history, settings)
    normalized = text.strip().casefold().rstrip('?! .')
    # "Hey how are you" and "thanks, bye" are still small talk.
    normalized = re.sub(r"^(?:hi|hey|hello|hiya)[ ,!]+(?=how)", '', normalized)
    normalized = re.sub(r"^(?:thanks|thank you|thx|cheers|ok|okay)[ ,!.]+(?=(?:bye|goodbye|see you|take care)$)", '', normalized)
    if re.fullmatch(r'(?:what was|what(?:\'s| is)|remind me(?: of)?) my (?:first|original) (?:message|mesage|question)', normalized):
        if isinstance(first_message, str) and (not settings or settings.get('enabled', True)):
            return 'Your first message was: “' + first_message + '”'
        return "I don't have the first message saved in this conversation."
    if normalized in {'ok', 'okay', 'alright', 'all right', 'got it', 'understood'}:
        return 'Got it. Let me know what else you would like to know.'
    if re.fullmatch(r'(?:thanks(?: a lot| very much)?|thank you(?: very much| so much)?|cheers|'
                    r'much appreciated|gracias|muchas gracias|merci|merci beaucoup|شكرا|شكرًا)', normalized):
        return "You're welcome!"
    if re.fullmatch(r"(?:i(?: am|['’]m) (?:good|fine|well)(?:[ ,]+thanks)?|all good|doing well)", normalized):
        return "Glad to hear it. What can I help you with?"
    if re.fullmatch(r'(?:bye|goodbye|see you|take care|good night|adiós|au revoir|مع السلامة)', normalized):
        return 'Take care!'
    if normalized in {'ty', 'thx', 'tysm'}:
        return "You're welcome!"
    if normalized in {'no thanks', 'not now', "that's all", 'that’s all', 'that is all', 'nothing else'}:
        return "No problem. I'm here if you need anything else."
    if re.fullmatch(r"(?:how(?:['’]d| did) your day go|how (?:was|is) your day|how are you|how r u|hru)", normalized):
        previous = [row['content'] for row in history if row['role'] == 'assistant']
        first = "Thanks for asking! I'm here and ready to help. How are you doing?"
        return ("Still here and ready to help—thanks for checking in!" if first in previous else first)
    definition = _definition(text)
    if definition:
        if isinstance(facts, dict) and (not settings or settings.get('enabled', True)):
            facts.pop(definition[0].casefold(), None)
            facts[definition[0].casefold()] = {'term': definition[0], 'meaning': definition[1]}
            while len(facts) > 6:
                facts.pop(next(iter(facts)))
        return f"Got it—you mean {definition[0]} = {definition[1]} in this conversation."
    recall = re.fullmatch(
        r'(?:does\s+(.+?)\s*=\s*what|what does\s+(.+?)\s+(?:mean|stand for)|'
        r'what did i say\s+(.+?)\s+means|what did\s+(.+?)\s+mean(?: again)?|'
        r'remind me what\s+(.+?)\s+means|what did i tell you about\s+(.+?))', normalized)
    if recall:
        key = next(part for part in recall.groups() if part).strip()
        stored = facts.get(key) if isinstance(facts, dict) and (not settings or settings.get('enabled', True)) else None
        if (isinstance(stored, dict) and str(stored.get('term', '')).casefold() == key
                and _definition(f"{stored.get('term', '')} = {stored.get('meaning', '')}")):
            return f"You said {stored['term']} = {stored['meaning']}."
        for row in reversed(history):
            remembered = _definition(row['content']) if row['role'] == 'user' else None
            if remembered and remembered[0].casefold() == key:
                return f"You said {remembered[0]} = {remembered[1]}."
        if '=' in text or normalized.startswith('what did i say'):
            return f"What does {key} refer to? I don't have a meaning for it in this conversation."
    if not history and not first_message and re.search(
            r'\b(?:did i tell you|have i told you|did i mention|have i mentioned)\b', normalized):
        return "I don't have that detail available in this conversation. Could you tell me again?"
    return None

_WA_YES = re.compile(r'(?:yes|yeah|yh|yep|yup|yea|sure|yes please|yeah please)[.! ]*', re.I)
_MAIN_TRADE = 'Is selling alcohol your main business?'
_ACTIVITY = re.compile(r"\b(?:sell(?:s|ing)?|stock|serve|retail(?:er)?|shop|store|merchant|business|"
                       r"licen[cs]e|pub|brewery|distillery|winery|bar|dealer|distributor)\b")
_MIXED = re.compile(r'\b(?:also|mixed|alongside|grocer\w*|restaurant|cafe|supermarket|convenience|'
                    r'food|part of|some|side(?:line)?|occasionally|as well|minority)\b')


def _trade_context(value, previous, applications):
    """Track the buyer's description, never an approval or rejection."""
    # Remove only the exempt product, not another activity in the same sentence.
    trade = re.sub(r"\b(?:alcohol[- ]?free|non[- ]?alcoholic|zero[- ]?alcohol|0% alcohol)"
                   r"(?: (?:wine|beer|spirits|cider|gin|liquor))?\b|"
                   r"\b(?:don't|do not|never|no longer) (?:sell|serve|stock) (?:any )?alcohol\b",
                   ' ', value)
    if (_ACTIVITY.search(trade) and not re.search(r'\b(?:discuss|mention|write about|cleaning|sanitiser)\b', trade)
            and 'alcohol' in applications.screen_application({'description': trade})['flags']):
        if _MIXED.search(value) or re.search(r'\b(?:and|plus|too|not (?:our |my )?(?:main|primary))\b', value):
            return 'mixed'
        if re.search(r'\b(?:mainly|primarily|only|speciali[sz]e|off[- ]?licen[cs]e|brewery|winery|distillery|pub|'
                     r'(?:alcohol|wine|beer|liquor|spirits|bottle) (?:shop|store|retailer|merchant|bar))\b', trade):
            return 'primary'
        return 'unclear'
    if trade != value:
        return None
    if previous and re.search(r"\b(?:actually|instead|correction|i meant|no[, ])", value):
        if re.search(r"\b(?:i|we) (?:own|run|operate|sell|provide)\b|\b(?:my|our) business is\b", value):
            return None
    return previous


def whatsapp_reply(text, session, tenant):
    """Handle short turns before retail routing. Keep sales policy scoped to V7 itself."""
    from service import business_applications as applications, subscriptions

    value = ' '.join(text.casefold().replace('’', "'").split()).rstrip('?.!')
    history = session.get('conversation_history') or []
    last = history[-1]['content'] if history and history[-1].get('role') == 'assistant' else ''
    yes = bool(_WA_YES.fullmatch(value))
    if subscriptions.internal_business(tenant):
        previous = (session.get('sales_agent') or {}).get('wa_activity') if history else None
        activity = previous
        pending = previous == 'unclear' and last.endswith(_MAIN_TRADE)
        if pending and (yes or value in {'no', 'nope', 'nah'}):
            activity = 'primary' if yes else 'mixed'
        else:
            activity = _trade_context(value, previous, applications)

        if activity:
            session['_wa_activity'] = activity
        scope = re.search(r'\b(?:all|any|every|which|what(?: types? of)?) (?:businesses|business|companies|company|industries|sectors)\b', value)
        followup = yes or re.search(r'\b(?:eligible|eligibility|support|apply|accept|work with|use v7|'
                                    r'pricing|price|plans?|packages?|subscriptions?|recommend|sign up|how much)\b', value)
        if activity and (activity != previous or followup or scope or _ACTIVITY.search(value)):
            # Explain published guidance only. Screening flags never decide an application.
            policy = applications.settings(public=True)['policy']
            if policy != applications.DEFAULT_POLICY:
                return 'The team reviews business activities under the current application policy. I can’t confirm eligibility here.'
            if activity == 'primary':
                return 'Businesses mainly selling alcohol fall outside Vertex Seven’s service policy. The team reviews mixed businesses individually.'
            if activity == 'mixed':
                return 'The team reviews mixed businesses individually, including what the assistant would handle. I can’t promise approval.'
            return 'Vertex Seven reviews mixed businesses individually. ' + _MAIN_TRADE
        if not activity and (previous or re.search(r'\b(?:alcohol[- ]?free|non[- ]?alcoholic|zero[- ]?alcohol)\b', value)):
            return 'Thanks for clarifying. The team reviews what your business sells and how you’d use the assistant.'
        if scope and re.search(r'\b(?:provide|serve|support|accept|work|eligible|use|cover)\b', value):
            return 'Vertex Seven reviews each business and how it would use the assistant. What does your company sell or provide?'
        if re.search(r'\b(?:deliver(?:y|ies)?|ship(?:ping)?)\b', value) and not re.search(
                r'\b(?:webhook|message|email|whatsapp|notification|sms|receipt|failed)\w*\b', value):
            return ('Vertex Seven provides AI software. We don’t deliver goods. '
                    'Your assistant can answer customer questions using your own delivery policy.')
        if re.fullmatch(r'[a-z]\d', value) and value != 'v7' and 'postcode' not in last.lower():
            return 'Did you mean yes, or was that a typo?'
    if yes:
        # A direct answer belongs to the pending task and the existing action checks.
        agent = session.get('sales_agent') or {}
        if last.endswith('Did you mean yes, or was that a typo?'):
            return 'Thanks for clarifying.'
        if ('?' in last or agent.get('qualification_pending') or
                agent.get('next_action') not in (None, 'await_customer_question')):
            return None
        return 'Got it.'
    return None

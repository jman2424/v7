"""Public, tenant-scoped usage facts. Never infer an entitlement from silence."""
import re


def platform_policy():
    return {
        'email': {'unit': 'email-send', 'cap': 'none', 'funding': 'prepaid_ai'},
        'instagram': {'availability': 'pilot_disabled'},
    }


def describe(rule, *, provider=False):
    unit = rule['unit']
    if provider:
        verified = rule.get('provider_limit')
        return verified or 'Check the sending limits with your mail provider or tell the team which provider you use.'
    cap = rule.get('cap')
    if cap == 'none':
        answer = f"V7 doesn't set a separate {unit} cap."
    elif cap == 'fixed' and rule.get('limit'):
        answer = f"The {unit} limit is {rule['limit']}."
    else:
        return f"Ask the team to confirm the {unit} limit before planning a batch."
    if rule.get('funding') == 'prepaid_ai':
        answer += ' AI-assisted usage draws from your prepaid AI credits.'
    if rule.get('provider_limit'):
        answer += ' ' + rule['provider_limit']
    return answer


def resolve(question, prior, policy, *, pending_send=False):
    """Resolve only bounded public questions, leaving mixed/private turns to review."""
    if not policy or len(question) > 220:
        return None
    value = re.sub(r"[?.!,']", '', question.casefold().replace('’', "'")).replace('e-mail', 'email')
    value = ' '.join(value.split())
    words = set(value.split())
    if 'instagram' in words and policy.get('instagram', {}).get('availability') == 'pilot_disabled':
        if re.fullmatch(r'(?:(?:do you|does v7|can you|can v7|can i) (?:support|use|handle|connect|work with|reply to) |'
                        r'(?:what about|how about|and|is) )?instagram(?: (?:messages|dms|supported|available|included))?', value.strip()):
            return 'Instagram messaging is a disabled pilot. It is not available for live conversations.'
    rule = policy.get('email')
    if not rule or words - set(
        'how many much what whats is are do does there any a an the to on in of for per each at once '
        'can i we you v7 it have has set separate limit limits limited number maximum max cap capped quota '
        'allowance daily monthly day month email emails send sending sent outgoing outbound from my account '
        'mean meant those ones that and about with via through using provider mail gmail outlook please '
        'allowed be out by your able am talking referring actually just specifically '
        'would could there restrictions restriction ceiling volume throughput each every per '
        'that id like know to whats amount without unlimited any'.split()
    ):
        return None
    topic = bool(words & {'email', 'emails'})
    quantity = bool(words & {'limit', 'limits', 'limited', 'maximum', 'max', 'cap', 'capped', 'quota', 'allowance', 'many', 'restrictions', 'restriction', 'ceiling', 'volume', 'unlimited'})
    sending = bool(words & {'send', 'sending', 'sent', 'outbound', 'outgoing'})
    provider = bool(words & {'provider', 'gmail', 'outlook'})
    last = prior[-1].casefold() if prior else ''
    linked = re.search(r'\be-?mails?\b', last) and re.search(r'\b(?:limits?|many|cap|quota|maximum)\b', last)
    linked = pending_send or linked
    if not (topic or (linked and (sending or provider))):
        return None
    if not (quantity or (linked and (sending or provider))):
        return None
    if not quantity and not words & {'mean', 'meant', 'ones', 'from', 'sent', 'outgoing', 'provider', 'gmail', 'outlook'}:
        return None
    if provider or sending:
        return describe(rule, provider=provider)
    if linked:
        return describe(rule) + ' For incoming message limits, check your channel settings with the team.'
    return CLARIFY_SEND


CLARIFY_SEND = 'Do you mean outgoing emails or incoming messages handled by V7?'

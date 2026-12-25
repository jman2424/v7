"""Opt-in English callback readback. No outbound contact or provider changes."""
import re
import secrets

from service import analytics_db, business_operations

_LEAD = (
    r"(?:(?:(?:can|could|would) (?:you|your team|some(?:one|body)(?: from your team)?) )?"
    r"(?:please )?(?:call|ring|phone) me back"
    r"|(?:(?:can|could|would) you )?(?:please )?(?:request|arrange) a call ?back"
    r"|(?:can|could|may) i (?:please )?(?:get|have|request) a call ?back)"
    r"(?: please)?"
)
_REQUEST = re.compile(_LEAD + r"[?.!]*", re.I)
_NUMBER = re.compile(r"(?:\+44|0)(?:[ -]?\d){10}")
# A request that already carries the number: "call me back on 07700 900455".
_INLINE = re.compile(_LEAD + r"[?.!,]*\s*(?:(?:on|at|using|use|my (?:phone )?number is|number is|number)\s+)?("
                     + _NUMBER.pattern + r")(?: please)?[?.!]*", re.I)
_POSTCODE = re.compile(r"[A-Z]{1,2}\d[A-Z\d]?\s?\d[A-Z]{2}", re.I)
_NAME = re.compile(r"(?:my name is |i['’]m |name )([^\W\d_]+(?:[ '-][^\W\d_]+){0,2})", re.I)


def is_request(text):
    value = text.strip()
    return bool(_REQUEST.fullmatch(value) or _INLINE.fullmatch(value))


def advance(text, source, previous=None, *, uncertain=False):
    """Return the next draft and prompt. A positive confirmation is a separate turn."""
    value = text.strip().rstrip('?.!')
    if previous is None:
        inline = _INLINE.fullmatch(value)
        if not inline and not _REQUEST.fullmatch(value):
            return None
        # A number the caller says outranks the caller ID.
        phone = re.sub(r'[ -]', '', inline[1]) if inline else source if _NUMBER.fullmatch(source) else ''
        state = {'attempt':0, 'phone':phone}
        if uncertain:
            return state, 'Did you want a callback? Please say the number or say cancel.'
    else:
        state = {**previous, 'attempt':previous['attempt'] + 1}
        if state['attempt'] > 5 or value.casefold() in {'cancel','stop','forget it'}:
            return {}, 'Callback cancelled.'
        if uncertain:
            return state, 'I missed that. Please repeat the correction or say cancel.'
        if value.casefold() in {'yes','correct','yes please','confirm','that is correct'} and state.get('ready'):
            return state, ''
        value = re.sub(r'^(?:no[, ]+|actually[, ]+)', '', value, flags=re.I)
        number = re.sub(r'^(?:my number is |use |number )', '', value, flags=re.I)
        postcode = re.sub(r'^(?:my postcode is |postcode )', '', value, flags=re.I)
        name = _NAME.fullmatch(value)
        if _NUMBER.fullmatch(number):
            state['phone'] = re.sub(r'[ -]', '', number)
        elif _POSTCODE.fullmatch(postcode):
            state['postcode'] = postcode.upper().replace(' ', '')
        elif name and len(name[1]) <= 48:
            state['name'] = name[1]
        else:
            state['ready'] = False
            return state, 'Please repeat the number, say my name is, or say cancel.'
    if not state['phone']:
        return state, 'What UK number should the team call?'
    state['ready'] = True
    parts = []
    if state.get('name'):
        parts.append(state['name'])
    if state.get('postcode'):
        parts.append('postcode ' + ' '.join(state['postcode']))
    parts.append('call back on ' + ' '.join(state['phone'].replace('+44','0')))
    return state, ', '.join(parts) + '. Say yes to save or correct the details.'


def step(container, call, turn, text, ref, config, uncertain):
    """Return a draft reference, spoken prompt and number of call turns consumed."""
    memory = container.for_tenant(call.tenant).handler.memory
    sid = 'phone-callback:' + call.sid
    prior = memory.get(sid, 'pending_callback') if ref else None
    if ref and (not prior or prior.get('ref') != ref):
        return None
    result = advance(text, call.source, prior, uncertain=uncertain)
    if not result:
        return None
    state, prompt = result
    if not state:
        memory.clear(sid)
        return '', prompt, 0
    if prompt:
        state['ref'] = secrets.token_hex(12)
        memory.set(sid, 'pending_callback', state, ttl=180)
        if memory.get(sid, 'pending_callback') != state:
            return '', 'I could not confirm those details. Please contact the team directly.', 0
        return state['ref'], prompt, 0
    description = 'Callback requested on ' + state['phone']
    if state.get('name'):
        description += ' for ' + state['name']
    if state.get('postcode'):
        description += ', postcode ' + state['postcode']
    job, _ = business_operations.enqueue(call.tenant, 'phone', call.sid+':'+str(turn), 'phone:'+call.sid,
        call.source, {'recipient':call.recipient, 'call':call.sid, 'turn':turn, 'text':description,
                      'mode_at_intake':'review','language':config['language'],'confirmed_callback':True},
        daily_limit=config['daily_limit'], turn_limit=config.get('turn_limit', 12))
    from service import channel_worker
    channel_worker.wake()
    if not job or job['payload'].get('text') != description or not job['payload'].get('confirmed_callback'):
        return None
    identifier = 'phone:callback:' + job['id']
    # The operation and the lead have database uniqueness keys. Retry repairs an interrupted write.
    if business_operations.phone_turn_superseded(call.tenant, job):
        return None
    if not analytics_db.get_leads(tenant=call.tenant, lead_id=identifier):
        analytics_db.upsert_lead(tenant=call.tenant,lead_id=identifier,session_id='phone:'+call.sid,
                                 name=state.get('name'),phone=state['phone'])
    rows = analytics_db.get_leads(tenant=call.tenant,lead_id=identifier)
    if len(rows) != 1 or rows[0]['phone'] != state['phone'] or rows[0]['name'] != state.get('name'):
        return '', 'I could not verify that request. Please contact the team directly.', 1
    from service.channel_activity import record
    record(call.tenant, 'phone', job['id'], 'received', 'verified', 'routed', 'needs_review',
           reason='callback_confirmed', call_milestone=(call.sid, 'callback_saved'))
    return '', 'Callback request saved for team review.', 1

"""Local delivery switches. Never change credentials, billing or provider registration."""
import re
from service.business_management import revision

CHANNELS = ('web', 'whatsapp', 'phone', 'email')


def public_address(value):
    if not isinstance(value,str) or len(value)>254 or value.count('@') != 1:
        return False
    local, domain = value.split('@')
    if len(local)>64 or not all(re.fullmatch(r'[A-Za-z0-9_+-]+', part) for part in local.split('.')):
        return False
    labels = domain.split('.')
    return (len(labels)>1 and bool(re.fullmatch('[A-Za-z]{2,63}', labels[-1]))
            and all(re.fullmatch('[A-Za-z0-9-]{1,63}', part) and not part.startswith('-')
                    and not part.endswith('-') for part in labels))


def filename(channel):
    if channel not in CHANNELS:
        raise ValueError('unknown_channel')
    return 'delivery_' + channel + '.json'


def validate(channel, mode, email):
    choices = ('enabled', 'temporary', 'shutdown') if channel == 'web' else ('enabled', 'disconnected')
    if mode not in choices:
        raise ValueError('invalid_mode')
    if mode == 'temporary':
        if not public_address(email):
            raise ValueError('public_email_required')
        return {'mode':mode, 'email':email}
    return {'mode':mode}


def read(storage, tenant, channel):
    try:
        row = storage.read_json(tenant, filename(channel))
    except FileNotFoundError:
        row = None
    if row is None:
        return {'mode':'enabled', 'revision':revision(None)}
    return {**validate(channel, row['mode'], row.get('email')), 'revision':revision(row)}


def enabled(storage, tenant, channel):
    return read(storage, tenant, channel)['mode'] == 'enabled'


def evidence(storage, tenant):
    """Describe the version checked for this preview without returning any private documents."""
    from datetime import datetime, timezone, timedelta
    from service.business_read_cache import PUBLIC_DOCUMENTS
    from service.website_knowledge import current_website_knowledge
    from service import plan_catalog, subscriptions

    docs = {}
    for name in PUBLIC_DOCUMENTS:
        try:
            docs[name] = storage.read_json(tenant, name)
        except FileNotFoundError:
            continue
    if subscriptions.internal_business(tenant):
        docs['plans'] = plan_catalog.public_plans()
    site = current_website_knowledge(docs.get('website_knowledge.json'), (docs.get('store_info.json') or {}).get('website'))
    refresh = site.get('fetched_at')
    try:
        stale = datetime.now(timezone.utc) - datetime.fromisoformat(refresh) > timedelta(days=30)
    except (ValueError, TypeError):
        stale = True
    return {'version':revision(docs)[:12], 'website':str(site.get('source_url') or '').split('?')[0],
            'refreshed':refresh, 'pages':len(site.get('pages') or []),
            'import_status':('No matching website import' if not site.get('pages') else
                             'Refresh recommended' if stale else 'Partial import' if site.get('partial') else 'Current')}


def preview_turn(root, tenant, channel, text, identity):
    from service.channel_intelligence import needs_team, whatsapp_text
    from service import business_channels, channel_worker
    from service.reply_formatting import readable_reply
    from connectors.business_email import _email_parts

    session_id = identity['id']
    if channel == 'whatsapp':
        result = root.for_tenant(tenant).handler.handle(text, tenant=tenant, session_id=session_id, channel='test',
            metadata={'source':'console_test','preview_channel':'whatsapp'})
        if not result.get('reply') or result.get('intent') == 'system_error':
            raise ValueError('test_unavailable')
        reply = whatsapp_text(result, root.storage, tenant, question=text)
        return {'reply':reply,'outcome':'handoff' if needs_team(result) else 'link' if 'https://' in reply else 'answer',
                'source':(result.get('facts') or {}).get('source') or result.get('intent')}
    history = identity.get('history', [])
    job = {'tenant':tenant,'channel':'email','conversation_id':session_id, 'test_history':history,
           'payload':{'text':text, 'inbox_id':'preview','subject':''}}
    answer, routine = channel_worker._answer(root, job, text)
    # Keep only a bounded public topic in the signed token. Never include customer input.
    from service.buyer_scope import _topic, _words
    topic = _topic(_words(text))
    if 'https://' in answer and '/console/?apply=1' in answer:
        topic = 'apply'
    identity['history'] = (history + [{'apply':'apply','plans':'monthly subscriptions','credit':'AI credits',
                                      'setup':'setup assistance'}.get(topic, 'included' if 'included' in _words(text) else '')])[-3:]
    mode = business_channels.settings(root.storage, tenant)['email']['mode']
    parts = _email_parts(readable_reply(answer))
    return {'reply':parts['text'],'html':parts['html'], 'source':'Public business facts' if routine else 'Draft',
            'outcome':'review' if mode != 'automatic' or not routine else 'eligible for automatic reply'}

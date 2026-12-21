import pytest

from service.whatsapp_message_layout import plan_message_parts


def test_short_reply_is_unchanged():
    reply = 'Business costs £199/month. What channels do you need?'
    assert plan_message_parts(reply) == (reply,)


def test_prefers_paragraph_then_sentence_and_preserves_order():
    assert plan_message_parts('First point.\n\nSecond point. Read the next part.', target=25) == (
        'First point.', 'Second point.', 'Read the next part.')


def test_atomic_url_can_exceed_target_but_is_never_split():
    url = 'https://example.com/' + 'a' * 30 + '?ref=abc&sort=latest'
    parts = plan_message_parts(f'Here is the link. {url} Let me know.', target=24, limit=100)
    assert parts == ('Here is the link.', url, 'Let me know.')
    with pytest.raises(ValueError):
        plan_message_parts(url, target=24, limit=45)


def test_wrapping_preserves_tokens_and_limits():
    source = 'One two three four five six seven eight nine ten eleven twelve.'
    parts = plan_message_parts(source, target=16)
    assert ' '.join(parts).split() == source.split()
    assert all(len(part) <= 16 for part in parts)


def test_medium_reply_stays_together_but_long_reply_splits():
    from service.whatsapp_message_layout import plan_delivery_parts

    link = 'https://vertex-seven.com/#pricing'
    paragraph = 'Compare monthly fees and included channels. ' * 8
    medium = '\n\n'.join([paragraph.strip()] * 3 + [link])
    long = '\n\n'.join([paragraph.strip()] * 4 + [link])
    assert 600 < len(medium) <= 1200 < len(long)
    assert plan_delivery_parts(medium) == (medium,)
    chunks = plan_delivery_parts(long)
    assert 1 < len(chunks) <= 4
    assert ' '.join(chunks).split() == long.split()
    assert sum(link in chunk for chunk in chunks) == 1

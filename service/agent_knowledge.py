"""Rank already public tenant facts for the current customer task."""
from __future__ import annotations

import re


_STOP_WORDS = frozenset({
    'the', 'and', 'for', 'from', 'this', 'that', 'with', 'what', 'which',
    'how', 'can', 'could', 'would', 'you', 'your', 'our', 'have', 'does',
    'about', 'please', 'tell', 'want', 'need', 'are', 'was', 'into',
    'when', 'where', 'help', 'know', 'more', 'much', 'information', 'details',
    'work', 'works', 'also', 'not', 'but', 'will', 'there', 'some', 'like', 'any',
    'les', 'des', 'une', 'pour', 'avec', 'vous', 'quel', 'que',
    'los', 'las', 'una', 'para', 'con', 'por', 'como', 'puedo',
})


_TERM_CANONICAL = {
    'price': 'price', 'prices': 'price', 'pricing': 'price', 'cost': 'price', 'costs': 'price',
    'fee': 'price', 'fees': 'price', 'charge': 'price', 'charges': 'price',
    'deliver': 'delivery', 'delivers': 'delivery', 'delivery': 'delivery', 'deliveries': 'delivery',
    'shipping': 'delivery', 'postage': 'delivery',
    'return': 'return', 'returns': 'return', 'returning': 'return',
    'refund': 'return', 'refunds': 'return', 'exchange': 'return', 'exchanges': 'return',
    'cancel': 'cancel', 'cancels': 'cancel', 'cancellation': 'cancel', 'cancellations': 'cancel',
    'unsubscribe': 'cancel',
    'book': 'booking', 'books': 'booking', 'booking': 'booking', 'bookings': 'booking',
    'appointment': 'booking', 'appointments': 'booking',
    'reserve': 'booking', 'reservation': 'booking', 'reservations': 'booking',
    'discount': 'offer', 'discounts': 'offer', 'offer': 'offer', 'offers': 'offer',
    'deal': 'offer', 'deals': 'offer', 'promo': 'offer', 'promotion': 'offer', 'promotions': 'offer',
    'branch': 'location', 'branches': 'location', 'store': 'location', 'stores': 'location',
    'location': 'location', 'locations': 'location', 'shop': 'location', 'shops': 'location',
}


def _normalize_term(word):
    mapped = _TERM_CANONICAL.get(word)
    if mapped is not None:
        return mapped
    if len(word) > 4 and word.endswith('ies'):
        return word[:-3] + 'y'
    if len(word) > 3 and word.endswith('s') and not word.endswith(('ss', 'us', 'is')):
        return word[:-1]
    return word


def _terms(value):
    return {_normalize_term(word)
            for word in re.findall(r'[^\W_]+', str(value or '').casefold())
            if len(word) > 2 and word not in _STOP_WORDS}


def _public_text(value, depth=0):
    if depth > 4:
        return ''
    if isinstance(value, str):
        return value[:2000]
    if isinstance(value, dict):
        return ' '.join(_public_text(item, depth + 1) for item in list(value.values())[:40])
    if isinstance(value, list):
        return ' '.join(_public_text(item, depth + 1) for item in value[:30])
    return ''


def _relevance_for_terms(record, words):
    if not words:
        return 0
    title = ' '.join(str(record.get(key) or '') for key in ('name', 'title', 'question', 'sku', 'id')) \
        if isinstance(record, dict) else ''
    return 4 * len(words & _terms(title)) + len(words & _terms(_public_text(record)))


def relevance(record, question):
    return _relevance_for_terms(record, _terms(question))


def rank_public_records(rows, question, selected_ids=()):
    """Stable ranking; callers remain responsible for tenant/public filtering."""
    selected = set(selected_ids or ())
    words = _terms(question)
    return sorted(rows, key=lambda row: (
        isinstance(row, dict) and row.get('id') in selected,
        _relevance_for_terms(row, words),
    ), reverse=True)


def size_variant_family(name):
    """Recognise an explicitly size-labelled catalogue family, not a car model."""
    if not isinstance(name,str):
        return ''
    match=re.fullmatch(r'(.+?)\s*(?:[—–-]\s*)?\b(?:Small|Medium|Large)\b\s*'
                      r'(?:\(starting price\))?\s*',name,re.I)
    return match[1].strip(' —–-') if match else ''


def remembered_size_variants(knowledge,remembered):
    """Keep current public sibling prices when a follow-up changes size/model."""
    references=[remembered.get('selected_offering_id'),*remembered.get('offering_ids',[])]
    families=set()
    for key in references:
        row=knowledge.get(key) if isinstance(key,str) else None
        if isinstance(row,dict) and (family:=size_variant_family(row.get('name'))):
            families.add((family.casefold(),row.get('currency')))
    return [key for key,row in knowledge.items() if key.startswith(('product:','offering:'))
            and isinstance(row,dict) and row.get('public') is not False and row.get('active') is not False
            and (size_variant_family(row.get('name')).casefold(),row.get('currency')) in families][:9]


def displayed_catalogue_ids(text,knowledge):
    """Bind a short visible price list to unique, current public records.

    This recovers references when a model cited a combined pricing FAQ. A name
    prefix alone is insufficient: currency and exact price must also match.
    Ambiguous/mixed/incomplete lists are left for normal clarification.
    """
    from service.grounded_money import extract_money_claims, _structured_price
    normalize = lambda value:' '.join(re.findall(r'[^\W_]+',value.casefold()))
    candidates = [(key,row) for key,row in knowledge.items()
        if key.startswith(('product:','offering:')) and isinstance(row,dict)
        and row.get('active') is not False and row.get('public') is not False
        and isinstance(row.get('name'),str) and isinstance(row.get('currency'),str)
        and row.get('price_type') not in ('quote','quote_only','custom_quote')
        and row.get('pricing_mode') not in ('quote','quote_only','custom_quote')]
    found, fence = [], None
    for line in str(text or '').splitlines()[:100]:
        marker = re.match(r'^\s*(`{3,}|~{3,})',line)
        if marker:
            if not fence:
                fence = marker[1]
            elif marker[1][0]==fence[0] and len(marker[1])>=len(fence):
                fence = None
            continue
        if fence:
            continue
        option = re.match(r'^(?:([1-9]\d*)[.)]|[•*-])\s+(.+)$',line)
        if not option:
            continue
        if len(found)>=3 or (option[1] and int(option[1])!=len(found)+1):
            return []
        body = option[2]
        label = re.match(r'^(.*?)\s*(?:£|\$|€|GBP\b|USD\b|EUR\b)\s*[+\-−]?\d',body,re.I)
        prices = extract_money_claims(body)
        if not label or not prices or len(prices)!=1:
            return []
        name = normalize(label[1].strip(' \t:—–-'))
        matches = [key for key,row in candidates if _structured_price(row) in prices
            and (normalize(row['name'])==name
                 or (len(name.split())>=2 and normalize(row['name']).startswith(name+' ')))]
        if len(matches)!=1 or matches[0] in found:
            return []
        found.append(matches[0])
    return found if len(found)>=2 else []


def response_focus(question, remembered):
    """Cheap task hints, never a source of facts, permissions or canned answers."""
    personal_choice = re.search(
        r'\b(?:recommend|suggest|advise|help me (?:choose|pick|decide|find)|'
        r'right (?:plan|option|service|product)|which (?:plan|one|option|service)|'
        r'what(?:\'s| is| would) (?:best|suit|right) for)\b', question, re.I)
    previous = remembered.get('previous_agent', {})
    if previous.get('qualification_declined') is True or previous.get('qualification_paused') is True:
        return 'answer_current_question'
    quotations = remembered.get('customer_statements', []) + previous.get('requirements', [])
    customer_context = question + ' ' + ' '.join(row[:300] for row in quotations[-6:] if isinstance(row, str))
    customer_scenario = re.search(r"\b(?:I (?:run|own|manage|operate)|my (?:business|company|shop)|"
                                  r"our (?:business|company|shop)|configur\w*|set (?:it|this|your service) up)\b", customer_context, re.I)
    catalogue = re.search(r'\b(?:plans?|prices?|pricing|costs?|compare|buy|purchase|subscription)\b', question, re.I)
    if personal_choice:
        known = previous.get('requirements', []) or remembered.get('customer_statements', [])
        # Context may be incomplete; its presence never proves suitability.
        return 'reason_about_personalised_choice' if known or re.search(r'\d', question) else 'ask_one_missing_requirement_before_recommending'
    if re.search(r'\b(?:compare|comparison|difference between|versus|which is better)\b|\bvs\.?(?=\s|$)', question, re.I):
        return 'compare_options_clearly'
    if not catalogue and (customer_scenario or previous.get('intent') == 'setup'):
        return 'apply_configurable_capabilities_to_customer_problem'
    return 'answer_current_question'


def prioritize_knowledge(knowledge, question, remembered):
    """Keep relevant structured facts ahead of large imported website passages.

    Previous choices retain their references, but past assistant replies cannot
    outweigh a customer's new question. The existing context size cap still
    applies after ranking; no new data is fetched or permissions expanded here.
    """
    from service.faq_integrity import safe_public_faqs
    scenario = response_focus(question, remembered) == 'apply_configurable_capabilities_to_customer_problem'
    if scenario and isinstance(knowledge.get('business'), dict):
        # Even an identity record can carry an unrelated nested plan table.
        # Keep it available on explicit plan turns; never mutate the source.
        knowledge = {**knowledge, 'business': {key: value for key, value in knowledge['business'].items()
                                             if key != 'subscription_plans'}}
    faq_rows = [row for key, row in knowledge.items() if key.startswith(('faq:', 'matched_faq:'))]
    safe_faqs = {id(row) for row in safe_public_faqs(faq_rows)}
    words = _terms(question)
    faq_doc_terms = {key: _terms(_public_text(row))
                     for key, row in knowledge.items()
                     if key.startswith(('faq:', 'matched_faq:')) and isinstance(row, dict)}
    faq_df = {word: sum(1 for terms in faq_doc_terms.values() if word in terms) for word in words}
    unique_faq_words = {word for word, count in faq_df.items() if count == 1}
    faq_titles = {key: _terms(row.get('question', ''))
                     for key, row in knowledge.items()
                     if key.startswith(('faq:', 'matched_faq:')) and isinstance(row, dict)
                     and id(row) in safe_faqs}

    def _score(key, row):
        base = _relevance_for_terms(row, words)
        if key in faq_doc_terms and unique_faq_words:
            # Specific brand/model/topic terms that appear in only one FAQ should
            # outrank generic terms shared across many general guides.
            title_hits = len(unique_faq_words & faq_titles.get(key, set()))
            body_hits = len(unique_faq_words & faq_doc_terms[key])
            base += 4 * title_hits + 2 * body_hits
        return base

    scores = {key: _score(key, row) for key, row in knowledge.items()}
    title_matches = {key: len(words & title) for key, title in faq_titles.items()}
    focused = any(title_matches.values())
    # A certification, date or model appearing only in an answer can still be
    # necessary alongside a title-matched topic. Do not confuse that evidence
    # with repeated generic words in a long, unrelated FAQ answer.
    answer_only_terms = words - set().union(*faq_titles.values())
    catalogue_task = any(
        scores[key] > 0 and (key.startswith(('product:', 'offering:'))
            or key.startswith(('faq:', 'matched_faq:')) and isinstance(row, dict) and re.search(
                r'\b(?:classif\w*|sizing|size (?:bands?|guide|categor\w*))\b',
                str(row.get('question', '')), re.I))
        for key, row in knowledge.items())

    def catalogue_condition(row):
        return bool(catalogue_task and isinstance(row, dict) and re.search(
            r'\b(?:pricing|prices?|estimates?|quotes?|inspection|deposits?|fees?|minimum|'
            r'classif\w*|sizing|size (?:bands?|guide|categor\w*))\b',
            str(row.get('question', '')), re.I))

    def usable(key, row):
        if not key.startswith(('faq:', 'matched_faq:')):
            return True
        # Older callers can supply an already curated answer-only source. It
        # has no question identity to compare, and remains subject to the
        # existing statement/price validator. Stored FAQs are checked earlier.
        if isinstance(row, dict) and not row.get('question') and not row.get('q'):
            return row.get('active') is not False and row.get('public') is not False
        if id(row) not in safe_faqs:
            return False
        # A strong topic match must not compete with incidental words in a
        # different FAQ's long answer. Keep consequential catalogue conditions
        # and classification guides even if their titles use different words.
        return (not focused or title_matches.get(key, 0) > 0 or catalogue_condition(row)
                or bool(answer_only_terms & _terms(_public_text(row))))

    pinned = ['business', 'current_platform_offer', remembered.get('selected_offering_id')]
    narrow = len(knowledge) > 24
    pinned += remembered.get('offering_ids', [])
    # Keep current lower-priced candidates in large catalogues without making
    # them part of the customer's shortlist or treating them as a selection.
    pinned += remembered.get('alternative_ids', [])
    pinned += remembered_size_variants(knowledge,remembered)
    # Many near-identical price variants can outrank the rule needed to choose
    # between them. Keep bounded public sizing/classification guidance alongside
    # a matching catalogue task, even when a new model name has no literal match.
    if catalogue_task:
        guides = [key for key,row in knowledge.items() if key.startswith(('faq:','matched_faq:'))
            and isinstance(row,dict) and re.search(
                r'\b(?:classif\w*|sizing|size (?:bands?|guide|categor\w*))\b',
                str(row.get('question',''))+' '+str(row.get('answer',''))[:160],re.I)]
        guides.sort(key=lambda key: scores[key], reverse=True)
        # Keep the specific clarification plus the core band examples; one
        # generic guide must not displace either side of that decision.
        pinned += guides[:3]
    ordered = {key: knowledge[key] for key in pinned
               if isinstance(key, str) and key in knowledge and usable(key, knowledge[key])}
    candidates = [(key, row) for key, row in knowledge.items() if key not in ordered and usable(key, row)]
    related = [(key, row) for key, row in candidates
               if not key.startswith('website:') and key != 'business_core'
               and (key.startswith('matched_faq:') or scores[key] > 0
                    or (key.startswith('faq:') and catalogue_condition(row)))]
    related.sort(key=lambda pair: scores[pair[0]], reverse=True)
    has_faq_match = any(key.startswith(('faq:', 'matched_faq:')) for key, _ in related)
    for key, row in related[:12] if narrow else related:
        ordered[key] = row
    # Bounded business rules and details supplement individually cited offerings.
    if 'business_core' in knowledge:
        ordered['business_core'] = knowledge['business_core']
    for key, row in candidates:
        if key.startswith('website:'):
            ordered[key] = row
            if narrow and sum(name.startswith('website:') for name in ordered) >= 2:
                break
    # Do not send every unrelated FAQ and catalogue record on every turn.
    # Context is rebuilt for each question; current matches and remembered
    # choices have already been prioritised above. A small preview still helps
    # broad discovery requests that share no literal product-name vocabulary.
    max_items = 18 if narrow and len(related) >= 3 else 24
    for key, row in candidates if not narrow or not related else []:
        if len(ordered) >= max_items:
            break
        if has_faq_match and key.startswith(('faq:', 'matched_faq:')) and scores[key] == 0:
            continue
        if scenario and key not in {'business', 'business:identity', 'business_core'} and scores[key] == 0:
            # Rebuilt each turn: a customer problem is not a request to preview
            # every tariff and formal policy. Explicit follow-up pricing and
            # policy requests retain the normal broad-context fallback.
            continue
        if key not in ordered and not key.startswith('website:'):
            ordered[key] = row
    return ordered

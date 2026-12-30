"""Provider output contract; authorization remains in server-side validation."""


def known_identifiers_only(payload, knowledge, destinations, statements):
    """Drop identifiers that were never supplied, as the per-question lists used to prevent.

    What remains passes every citation, claim, selection and navigation check unchanged.
    """
    def known(value, allowed):
        return [key for key in value if isinstance(key, str) and key in allowed] if isinstance(value, list) else value

    result = {**payload, 'sources': known(payload.get('sources'), knowledge)}
    for field, allowed in (('statement_ids', statements), ('navigation', {row['id'] for row in destinations})):
        if field in payload:
            result[field] = known(payload[field], allowed)
    agent = payload.get('agent')
    if isinstance(agent, dict):
        agent = dict(agent)
        offerings = {key for key in knowledge if key.startswith(('product:', 'offering:'))}
        if 'offering_ids' in agent:
            agent['offering_ids'] = known(agent['offering_ids'], offerings)
        chosen = agent.get('selected_offering_id')
        if isinstance(chosen, str) and chosen not in offerings:
            agent['selected_offering_id'] = None
            if agent.get('selection_update') != 'clear':
                agent.update(selection_update='keep', selection_evidence=None)
        result['agent'] = agent
    return result


def response_format(knowledge, destinations, allowed_actions, *, intents, stages, actions, statements=None,
                    unchanging=False):
    """``unchanging`` leaves out this question's identifiers so the provider can reuse the instructions.

    Pair it with ``known_identifiers_only`` on the reply.
    """
    if statements is None:
        from service.grounded_statements import statement_catalog
        statements = statement_catalog(knowledge)
    def object_(properties):
        return {'type': 'object', 'properties': properties,
                'required': list(properties), 'additionalProperties': False}

    def strings(limit, *, choices=None):
        result = {'type': 'array', 'items': {'type': 'string', 'minLength': 1, 'maxLength': 180}, 'maxItems': limit}
        if choices is not None and not unchanging:
            if choices:
                result['items']['enum'] = sorted(choices)
            else:
                result['maxItems'] = 0
        return result

    offerings = sorted(key for key in knowledge if key.startswith(('product:', 'offering:')))
    update = object_({
        'add': strings(6), 'remove': strings(6), 'clear': {'type': 'boolean'},
        'evidence': {'type': 'string', 'minLength': 1, 'maxLength': 180},
    })
    update['properties']['add']['description'] = (
        'Exact contiguous excerpts from the current customer question, including connecting words. '
        'Never shorten, paraphrase or infer a requirement.')
    update['properties']['remove']['description'] = (
        'Copy exact strings from previous_agent.requirements that the current customer replaces or withdraws.')
    state = object_({
        'intent': {'type': 'string', 'enum': sorted(intents)},
        'stage': {'type': 'string', 'enum': sorted(stages)},
        'next_action': {'type': 'string', 'enum': sorted(actions)},
        'offering_ids': strings(3, choices=offerings),
        'selected_offering_id': {'type': ['string', 'null'], **({} if unchanging else {'enum': [None, *offerings]})},
        'selection_update': {'type': 'string', 'enum': ['keep', 'select', 'clear']},
        'selection_evidence': {'type': ['string', 'null'], 'minLength': 1, 'maxLength': 180,
                               'description': 'Exact current customer excerpt for a change, otherwise null.'},
        'requirements': strings(6),
        'requirements_update': {'anyOf': [update, {'type': 'null'}],
                                'description': 'Null unless adding, replacing or clearing a stated requirement.'},
    })
    for field, description in {
        'intent': 'Classify the current request. Cancellation uses cancel or policy; returns/policies use policy; a callback uses handoff even after a booking question.',
        'offering_ids': 'Only offerings discussed and cited in this answer. The previous shortlist is already in agent_context; do not repeat uncited old IDs.',
        'selected_offering_id': 'Only an explicit positive customer choice or a previous verified choice. A recommendation or stated need is not a choice.',
        'requirements': 'Copy exact contiguous customer excerpts or exact previous requirements, including connecting words. Never paraphrase; an empty array is valid.',
    }.items():
        state['properties'][field]['description'] = description
    sources = strings(12, choices=list(knowledge))
    sources.update(minItems=0, description='Choose evidence before writing the answer. Include the product:/offering: ID of every offering discussed, '
                   'and the source_id of every selected statement, as well as form/capability facts used. '
                   'Business identity and general policies do not support a product price or description. '
                   'For kind conversation use []; no business facts or policy claims are allowed. '
                   'For a greeting, cite the available business identity as context.')
    schema = object_({
        'kind': {'type': 'string', 'enum': ['answer', 'greeting', 'clarification', 'refusal', 'conversation']},
        'sources': sources,
        'statement_ids': strings(3, choices=list(statements)),
        'navigation': strings(3, choices=[row['id'] for row in destinations]),
        'requested_action': {'type': ['string', 'null'], 'enum': [None, *allowed_actions],
                             'description': 'Null for informational pricing/process questions. Select an enabled form when the customer asks for it; callback requires agent.intent handoff.'},
        'agent': state,
        # Structured output follows property order. Choose evidence/state first
        # so prose is conditioned on those choices, rather than citing it later.
        'answer': {'type': 'string', 'maxLength': 4000,
                   'description': 'Brief customer-facing answer supported by the sources already selected. Use blank lines between options; navigation buttons supply links.'},
    })
    schema['properties']['statement_ids']['description'] = (
        'Select complete published policy/process statement IDs from approved_statements and cite '
        'their source_ids. The server renders their full wording for protected requests. Never '
        'invent timing, conditions or team capabilities. An empty array is valid when no statement applies.')
    if unchanging:
        for row, place in ((sources, 'the keys of knowledge'), (state['properties']['offering_ids'], 'the keys of knowledge'),
                           (state['properties']['selected_offering_id'], 'the keys of knowledge'),
                           (schema['properties']['statement_ids'], 'the keys of approved_statements'),
                           (schema['properties']['navigation'], 'the ids in approved_destinations')):
            row['description'] = (row.get('description', '') + ' Copy identifiers exactly from ' + place + '.').strip()
    return {'type': 'json_schema', 'json_schema': {
        'name': 'grounded_business_agent', 'strict': True, 'schema': schema,
    }}

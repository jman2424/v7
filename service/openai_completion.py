"""Adapt the existing grounded Chat requests to the Responses API when required."""
import logging
from types import SimpleNamespace

_LOG = logging.getLogger(__name__)
# Off for this process once the provider refuses the option but accepts the same request without it.
_prefix_reuse = True


def _field(value, key, default=None):
    return value.get(key, default) if isinstance(value, dict) else getattr(value, key, default)


def _input(messages):
    result = []
    for message in messages:
        if _field(message, 'type') in {'reasoning', 'function_call', 'function_call_output', 'message'}:
            # Replay opaque prior output for stateless tool turns without inspecting reasoning.
            result.append(message)
            continue
        role, content = _field(message, 'role'), _field(message, 'content')
        if role == 'tool':
            result.append({'type': 'function_call_output', 'call_id': _field(message, 'tool_call_id'),
                           'output': content})
            continue
        if role not in {'system', 'developer', 'user', 'assistant'}:
            raise ValueError('unsupported_completion_message')
        if content is not None:
            result.append({'role': role, 'content': content})
        for call in _field(message, 'tool_calls', []) or []:
            function = _field(call, 'function')
            result.append({'type': 'function_call', 'call_id': _field(call, 'id'),
                           'name': _field(function, 'name'), 'arguments': _field(function, 'arguments')})
    return result


def responses_options(options):
    options = dict(options)
    messages = options.pop('messages', [])
    result = {'model': options.pop('model'), 'input': _input(messages), 'store': False}
    result['max_output_tokens'] = options.pop('max_tokens')
    effort = options.pop('reasoning_effort', None)
    if effort is not None:
        result['reasoning'] = {'effort': effort}
    format_ = options.pop('response_format', None)
    if format_ is not None:
        if format_.get('type') == 'json_schema':
            format_ = {'type': 'json_schema', **format_['json_schema']}
        result['text'] = {'format': format_}
    tools = options.pop('tools', None)
    if tools is not None:
        result['tools'] = []
        for tool in tools:
            if tool.get('type') != 'function' or not isinstance(tool.get('function'), dict):
                raise ValueError('unsupported_completion_tool')
            result['tools'].append({'type': 'function', 'strict': False, **tool['function']})
    choice = options.pop('tool_choice', None)
    if choice is not None:
        if isinstance(choice, dict):
            if choice.get('type') != 'function':
                raise ValueError('unsupported_completion_tool_choice')
            choice = {'type': 'function', 'name': choice['function']['name']}
        result['tool_choice'] = choice
    options.pop('store', None)
    allowed = {'temperature', 'top_p', 'timeout', 'parallel_tool_calls', 'service_tier'}
    if set(options) - allowed:
        raise ValueError('unsupported_responses_option')
    return {**result, **options}


def normalize_response(response):
    """Only normalize the shape; prices and model identity use provider metadata."""
    text, calls = [], []
    for item in _field(response, 'output', []) or []:
        if _field(item, 'type') == 'message':
            for content in _field(item, 'content', []) or []:
                if _field(content, 'type') == 'output_text':
                    text.append(_field(content, 'text', ''))
        elif _field(item, 'type') == 'function_call':
            calls.append(SimpleNamespace(id=_field(item, 'call_id'), type='function', function=SimpleNamespace(
                name=_field(item, 'name'), arguments=_field(item, 'arguments'))))
    usage = _field(response, 'usage')
    normalized_usage = None if usage is None else SimpleNamespace(
        prompt_tokens=_field(usage, 'input_tokens'), completion_tokens=_field(usage, 'output_tokens'),
        prompt_tokens_details=_field(usage, 'input_tokens_details'),
    )
    return SimpleNamespace(model=_field(response, 'model'), service_tier=_field(response, 'service_tier'),
        usage=normalized_usage, choices=[SimpleNamespace(message=SimpleNamespace(
            role='assistant', content=''.join(text), tool_calls=calls or None),
            finish_reason='tool_calls' if calls else 'length' if _field(response, 'status') == 'incomplete' else 'stop')],
        # Callers that build further tool turns can retain opaque reasoning items without inspecting them.
        response_items=_field(response, 'output', []))


def _reusing_prefix(request, prefix):
    """Ask the provider to keep only the unchanging instructions, never customer or business text.

    Reused text costs a tenth of the price and is read faster. Without this the provider
    stores the whole request at a higher rate, although the rest differs every time.
    """
    first, *rest = request['input']
    content = first.get('content') if isinstance(first, dict) else None
    if not isinstance(content, str) or first.get('role') != 'system' or not content.startswith(prefix):
        return None
    parts = [{'type': 'input_text', 'text': prefix, 'prompt_cache_breakpoint': {'mode': 'explicit'}}]
    if len(content) > len(prefix):
        parts.append({'type': 'input_text', 'text': content[len(prefix):]})
    return {**request, 'input': [{'role': 'developer', 'content': parts}, *rest],
            'extra_body': {'prompt_cache_options': {'mode': 'explicit', 'ttl': '30m'}}}


def _create_response(client, options, prefix):
    global _prefix_reuse
    from openai import BadRequestError
    request = responses_options(options)
    reusing = _reusing_prefix(request, prefix) if prefix and _prefix_reuse else None
    if reusing is None:
        return client.responses.create(**request)
    try:
        return client.responses.create(**reusing)
    except BadRequestError:
        # Refused before any work, so nothing was billed. The caller still gets an answer.
        response = client.responses.create(**request)
        _prefix_reuse = False
        _LOG.warning('prompt_reuse outcome=refused_by_provider')
        return response


def create(client, options):
    from openai import OpenAI
    from service.model_settings import uses_responses
    options = dict(options)
    prefix = options.pop('reusable_prefix', None)
    if isinstance(client, OpenAI):
        # Bound one accounted request; retries must not multiply the configured timeout.
        client = client.with_options(max_retries=0)
    if uses_responses(options['model']):
        return normalize_response(_create_response(client, options, prefix))
    return client.chat.completions.create(**{**options, 'store': False})

"""Tenant-specific interpretation hints. Never an authority for facts or actions."""
import re

# A sector can refine a broad sales model. Audience is independent of both.
_SECTORS = {
    'software': r'saas|software as a service|software subscriptions?|cloud software',
    'food': r'food|restaurant|takeaway|catering|bakery|cafe|pizzeria|menu|dishes',
    'trades': r'trades?|tradesmen|tradespeople|plumb\w*|boiler\w*|electrician\w*|roofing|hvac|carpentry|builders?',
    'retail': r'retail(?:er)?s?|ecommerce|e commerce|shop|clothing|footwear',
    'services': r'professional services|consultancy|consulting|services',
}
_MODELS = {
    'retail': 'retail', 'subscriptions': 'subscriptions', 'appointments': 'appointments',
    'professional_services': 'services', 'project_services': 'projects',
    'hospitality': 'hospitality', 'property': 'property',
}
# Only these fixed strings can enter instructions or deterministic speech.
_GUIDES = {
    'software': ('Compare features, seats, integrations and billing periods. Separate plan access from usage charges.',
                 'What would you like the software to help you do?'),
    'subscriptions': ('Distinguish recurring fees, included benefits and usage.', 'What do you need from a subscription?'),
    'retail': ('Match product, variant, size and quantity before checking stock or fulfilment.',
               'Which item or model are you looking for?'),
    'food': ('Check menu items, portions and collection or delivery. Never infer allergen safety or cross-contact.',
             'Which dish or menu item are you interested in?'),
    'trades': ('Identify the job, urgency and service area. Distinguish estimates from confirmed call-outs.',
               'What work do you need done?'),
    'projects': ('Identify project scope, timing and constraints before discussing estimates.',
                 'What project do you have in mind?'),
    'services': ('Match the desired outcome to listed services and distinguish enquiry from booking.',
                 'What would you like help with?'),
    'appointments': ('Identify the service before timing. Never assume a slot is available.',
                     'Which service do you need an appointment for?'),
    'property': ('Distinguish listings, locations and viewing enquiries.', 'What kind of property are you looking for?'),
    'hospitality': ('Consider dates, party size and the type of visit.', 'What kind of visit are you planning?'),
    'businesses': ('Consider team requirements, volume and procurement. Never assume trade terms or discounts.',
                   'What does your organisation need help with?'),
}


def perspectives(context):
    """Return applicable hints in priority order, without using customer messages."""
    if not isinstance(context, dict):
        return ()
    core = context.get('business_core')
    core = core if isinstance(core, dict) else {}
    model = context.get('business_model')
    model = _MODELS.get(model) if isinstance(model, str) else None
    categories = context.get('categories')
    categories = categories[:8] if isinstance(categories, list) else []
    fields = [core.get('industry'), context.get('business_focus'), context.get('about'), *categories]
    signals = [re.sub(r'[_-]', ' ', s[:600].casefold()) for s in fields if isinstance(s, str)]
    audience = context.get('customer_type')
    b2b = audience == 'businesses' or (audience != 'individuals' and any(
        re.search(r'\b(?:b2b|business to business|wholesale)\b', s) for s in signals))
    sectors = []
    for signal in signals:
        matches = [k for k, pattern in _SECTORS.items() if re.search(r'\b(?:' + pattern + r')\b', signal)]
        if matches:
            sectors = matches
            break
    if 'software' in sectors:
        # An app for restaurants or retailers is still a software product.
        sectors = ['software']
    if model:
        # Avoid changing a configured business into one of its customers.
        compatible = {'subscriptions': 'software', 'hospitality': 'food', 'projects': 'trades',
                      'services': 'trades', 'retail': 'food'}.get(model)
        sectors = ([compatible] if compatible in sectors else []) + [model]
    elif not sectors and context.get('offering_type') == 'services':
        sectors = ['services']
    return tuple(sectors[:2] + (['businesses'] if b2b else []))


def guidance(context):
    """Build only fixed reasoning guidance. Raw business data stays in the facts payload."""
    return ('Represent the named business in the supplied facts. Separate its offerings from the '
            'customer\'s own business and from the platform hosting the assistant. Use the current '
            'question and earlier details to select relevant facts. Treat these hints as tentative, '
            'never evidence of policies, capabilities, prices or permission. Answer first and ask '
            'only for a missing detail that changes the answer. ' +
            ' '.join(_GUIDES[key][0] for key in perspectives(context)))


def opening(context):
    """Ask one industry-relevant question when no specific option is selected."""
    keys = perspectives(context)
    if 'software' in keys and 'businesses' in keys:
        return 'What does your team need the software to do?'
    if len(set(keys) - {'businesses', 'services'}) > 1 and context.get('business_model') not in tuple(_MODELS):
        return ''
    return _GUIDES[keys[0]][1] if keys else ''

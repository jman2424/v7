"""V7 strategy (default): grounded conversation, tools over tenant stores, planning and rendering."""
from __future__ import annotations

import difflib
import logging
import math
import re
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from handlers import backup_answers, plain_requests
from handlers.brain_v7 import BrainV7
from handlers.renderer_v7 import RendererV7
from service.sales_playbook import load_sales_playbook, offering_terms
from handlers.v7_catalog_helpers import (
    build_search_query as _build_search_query_helper,
    in_stock_alternatives as _in_stock_alternatives_helper,
    post_filter_items as _post_filter_items_helper,
    public_product_facts as _public_product_facts,
)
from service.tenant_sales_context import conversation_scope, build_tenant_sales_context, discovery_question
from service.validators import normalize_phone

logger = logging.getLogger("handler_v7")


class MessageHandlerV7:
    """
    V7 handler (crash-proof + smarter routing)

    Main fixes:
    - Real greeting detection only.
    - Smalltalk/meta-AI handled locally.
    - Out-of-scope detection handled cleanly.
    - Delivery / nearest-branch logic preserved.
    - Product typo handling delegated to the tenant catalog search.
    - Better product-ish detection.
    - One safe retry search for empty product results.
    """

    _GREETINGS = {
        "hello", "hi", "hey", "hiya", "yo", "sup",
        "asalam", "assalam", "salam", "asalaam", "salaam",
        "good morning", "good afternoon", "good evening",
    }

    _SMALLTALK = {
        "how are you", "how r u", "hru", "whats up", "what's up",
        "help", "can you help", "can u help", "need help",
        "is this ai", "are you ai", "are you real", "who are you",
        "not ai", "you're not ai", "youre not ai", "u not ai",
        "where is the ai", "were is the ai", "where's the ai", "wheres the ai",
    }

    _OUT_OF_SCOPE_HINTS = (
        "weather", "temperature outside", "forecast", "rain",
        "news", "headlines",
        "sports", "score", "match result",
        "stock", "crypto", "bitcoin",
        "translate this", "homework", "maths", "equation",
        "what time is it in",
    )

    _BUY_WORDS = (
        "price", "prices", "cost", "how much", "cheapest", "cheap", "offer", "deal",
        "recommend", "recommendation", "suggest", "suggestion", "options", "list",
        "full list", "catalog", "catalogue", "product", "products", "item", "items",
        "available", "stock", "buy", "purchase", "shop", "looking for", "need", "want",
        "service", "services", "consultation", "appointment", "quote", "estimate", "booking",
        "book", "hire", "install", "repair",
    )

    _EXPLICIT_SHOPPING_WORDS = (
        "buy", "purchase", "price", "prices", "cost", "how much", "cheapest",
        "offer", "deal", "recommend", "list", "catalog", "catalogue", "available",
        "show", "browse", "view", "products", "items", "in stock", "do you have",
        "have you got", "do you sell", "looking for", "need", "want",
        "service", "services", "consultation", "appointment", "quote", "estimate", "booking",
        "book", "hire", "install", "repair",
    )

    _SEARCH_STOP_WORDS = {
        "a", "an", "and", "any", "available", "buy", "catalog", "catalogue", "do",
        "for", "have", "i", "in", "is", "item", "items", "list", "looking", "me",
        "need", "of", "product", "products", "recommend", "show", "some", "the",
        "to", "want", "what", "with", "you", "your",
    }

    # "Cheapest thing" and "anything under £5" rank the whole range.
    _RANKED_FILLER = frozenset(
        "thing things anything something one ones stuff whats s got sell there priciest dearest".split())

    _BROWSE_ALL_PAT = re.compile(
        r"\b(show|browse|list|see|view)?\s*(all|full|entire|whole)?\s*"
        r"(products?|items?|services?|offerings?|catalog|catalogue|range)\b",
        re.I,
    )

    _POSTCODE_FULL = re.compile(r"\b([A-Z]{1,2}\d[A-Z\d]?)\s*(\d[A-Z]{2})\b", re.I)
    _POSTCODE_OUTWARD = re.compile(r"\b([A-Z]{1,2}\d[A-Z\d]?)\b", re.I)

    _BRANCH_PHRASES = (
        "nearest branch",
        "nearest store",
        "closest branch",
        "closest store",
        "near me",
        "nearby",
        "which branch",
        "what branch",
        "where is the nearest",
        "where is your nearest",
        "where is the closest",
        "where are you located",
        "what is my nearest branch",
    )

    _DELIVERY_PHRASES = (
        "delivery",
        "deliver",
        "do you deliver",
        "can you deliver",
        "deliver to",
        "deliveries",
        "delivery to",
    )

    _HANDOFF_PHRASES = (
        "speak to someone",
        "speak with someone",
        "talk to someone",
        "talk to a person",
        "human agent",
        "real person",
        "call me back",
        "contact me",
        "customer service",
        "book a consultation",
        "arrange a consultation",
        "book a call",
        "schedule a call",
        "book an appointment",
        "schedule an appointment",
        "arrange an appointment",
        "get a quote",
        "request a quote",
        "request a callback",
    )
    _PHONE_CANDIDATE = re.compile(r"(?:\+?\d[\d\s().-]{7,}\d)")
    _EMAIL_CANDIDATE = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I)
    _HANDOFF_NAME_CANDIDATE = re.compile(
        r"\b(?i:my name is|this is|i am|i['’]m)\s+"
        r"([A-Z][A-Za-z'-]*(?:\s+[A-Z][A-Za-z'-]*){0,3})"
    )
    _COMPARISON_REQUEST = re.compile(
        r"\b(?:compare|comparison|difference between|versus)\b|\bvs\.?(?=\s|$)",
        re.I,
    )
    _COMPARISON_SEPARATOR = re.compile(r"\s+(?:and|with|versus|vs\.?)\s+", re.I)
    _STORE_INFO_PHRASES = (
        "how can i contact",
        "how do i contact",
        "contact details",
        "phone number",
        "telephone number",
        "email address",
        "what is your number",
        "what's your number",
        "your website",
        "website address",
        "tell me about your business",
        "about the business",
    )
    _OFFER_REQUEST = re.compile(
        r"\b(?:offers?|deals?|discounts?|promotions?|sales?|specials?|bogo|buy\s+(?:1|one)\s+get\s+(?:1|one)|\d{1,3}(?:\.\d{1,2})?\s*%\s*off)\b",
        re.I,
    )
    _PRICE_REQUEST = re.compile(r"\b(?:prices?|pricing|costs?|how much)\b", re.I)
    _NAMED_ITEM_REQUEST = re.compile(
        r"\b(?:prices?|pricing|costs?|how much|in stock|available|order)\b", re.I)
    _PRICE_WORDS = frozenset("price prices pricing cost costs much stock order like take get one kilo kilos kg x".split())
    _SIGNUP_OFFER_REQUEST = re.compile(
        r"\b(?:sign(?:ing)?[ -]?up|register(?:ing|ed|ation)?|new (?:customers?|members?|accounts?)|newsletter|welcome)\b", re.I)
    _SELECTION_NUMBER = re.compile(r"^\s*(?:option\s*)?([1-9]|1[0-2])\s*[.)]?\s*$", re.I)
    _SELECTION_ACTIONS = {
        "compare_or_price_selection",
        "select_available_alternative",
        "select_compared_product",
    }

    def __init__(self, deps: Any):
        self.catalog = getattr(deps, "catalog", None)
        self.policy = getattr(deps, "policy", None)
        self.geo = getattr(deps, "geo", None)
        self.faq = getattr(deps, "faq", None)
        self.offers = getattr(deps, "offers", None)
        self.synonyms = getattr(deps, "synonyms", None)
        self.overrides = getattr(deps, "overrides", None)
        self.logger = getattr(deps, "logger", None)
        self.business_name = str(getattr(deps, "business_name", "") or "").strip()
        profile = getattr(deps, "business_profile", None)
        self.business_profile = profile if isinstance(profile, dict) else {}
        self.rewriter = getattr(deps, "rewriter", None)
        self.sales_playbook = load_sales_playbook(self.overrides)
        self.offering_singular, self.offering_plural = offering_terms(self.sales_playbook)
        self.sales_context = build_tenant_sales_context(
            self.business_profile,
            self.sales_playbook,
            self._catalog_categories(),
        )

        self.business_core = None
        storage = getattr(self.catalog, 'storage', None)
        self.module_storage = storage
        self.tenant_key = getattr(storage, 'tenant_key', None)
        self.website_knowledge = {}
        self.sales_actions = {}
        self.website_destinations = []
        if storage is not None:
            from service.website_destinations import load
            try:
                self.website_destinations = load(storage, storage.tenant_key)
            except ValueError:
                logger.warning('Invalid website destinations; navigation disabled')
            try:
                knowledge = storage.read_json(storage.tenant_key, 'website_knowledge.json')
                from service.website_knowledge import current_website_knowledge
                self.website_knowledge = current_website_knowledge(knowledge, self.business_profile.get('website'))
            except (FileNotFoundError, ValueError):
                pass
            from service.conversion_actions import ActionError, attach_booking_destination, load_actions
            try:
                self.sales_actions = load_actions(storage, storage.tenant_key)
            except ActionError:
                pass
            self.website_destinations = attach_booking_destination(self.website_destinations, self.sales_actions)
        if storage is not None:
            try:
                storage.read_json(storage.tenant_key, 'business_core.json')
            except FileNotFoundError:
                pass
            else:
                from service.business_core import BusinessCore
                self.business_core = BusinessCore(storage, storage.tenant_key)
                self.sales_context['business_core'] = self.business_core.public_context()

        self.brain = BrainV7(getattr(deps, "openai_client", None))
        tone_style, max_sentences = self._tone_settings()
        self.renderer = RendererV7(
            getattr(deps, "rewriter", None),
            self.business_name,
            tone_style=tone_style,
            max_sentences=max_sentences,
            offering_type=self.sales_playbook["offering_type"],
            business_context=self.sales_context,
        )

    # ------------------------------------------------------------------
    # PUBLIC
    # ------------------------------------------------------------------

    def request_copy(self):
        """Refresh public facts without mutating another request's runtime."""
        import copy
        storage = getattr(self.catalog, 'storage', None)
        if storage is None:
            return self
        local = copy.copy(self)
        from retrieval.catalog_store import CatalogStore
        from retrieval.faq_store import FAQStore
        from retrieval.policy_store import PolicyStore
        from retrieval.geo_store import GeoStore
        from retrieval.offer_store import OfferStore
        if isinstance(self.catalog, CatalogStore):
            local.catalog = self._optional_source('catalog_snapshot', self.catalog.snapshot, None)
        local.faq = self._optional_source('faq_snapshot', lambda: FAQStore(storage), None)
        local.policy = self._optional_source('policy_snapshot', lambda: PolicyStore(storage), None)
        local.geo = self._optional_source('geo_snapshot', lambda: GeoStore(storage), None)
        local.offers = self._optional_source('offer_snapshot', lambda: OfferStore(storage), None)
        def optional_document(filename):
            try:
                return storage.read_json(self.tenant_key, filename)
            except FileNotFoundError:
                return {}
        def profile():
            value = optional_document('store_info.json')
            if not isinstance(value, dict):
                raise ValueError('invalid_business_profile')
            return value
        local.business_profile = self._optional_source('profile_snapshot', profile, {})
        local.business_name = str(local.business_profile.get('name') or '').strip()
        local.sales_context = build_tenant_sales_context(local.business_profile, self.sales_playbook,
                                                        local._catalog_categories())
        if self.business_core:
            local.sales_context['business_core'] = self._optional_source(
                'core_snapshot', self.business_core.public_context, {})
        local.renderer = copy.copy(self.renderer)
        local.renderer.business_name = local.business_name
        local.renderer.business_context = local.sales_context
        from service.website_knowledge import current_website_knowledge
        raw = self._optional_source('website_snapshot',
            lambda: optional_document('website_knowledge.json'), {})
        local.website_knowledge = current_website_knowledge(raw, local.business_profile.get('website'))
        from service.website_destinations import load
        local.website_destinations = self._optional_source('destination_snapshot',
            lambda: load(storage, self.tenant_key), [])
        # Action enablement is deliberately not cached. Its loader validates
        # current configuration; malformed/revoked actions fail closed.
        from service.conversion_actions import attach_booking_destination, load_actions
        local.sales_actions = self._optional_source('action_snapshot',
            lambda: load_actions(storage, self.tenant_key), {})
        local.website_destinations = attach_booking_destination(local.website_destinations, local.sales_actions)
        return local

    def handle(self, user_text: str, ctx: Any, sess: Dict[str, Any]) -> Dict[str, Any]:
        t0 = time.perf_counter()
        user_text = (user_text or "").strip()

        request_id = self._get_request_id(ctx) or str(uuid.uuid4())[:12]
        tenant = getattr(ctx, "tenant", None) or "unknown"
        session_id = getattr(ctx, "session_id", None) or "unknown"
        channel = getattr(ctx, "channel", None) or "unknown"

        session_snapshot = {
            "postcode": (sess or {}).get("postcode"),
            "last_intent": (sess or {}).get("last_intent"),
            "last_category": (sess or {}).get("last_category"),
            "last_sku": (sess or {}).get("last_sku"),
        }
        session_state = {
            "has_postcode": bool(session_snapshot["postcode"]),
            "last_intent": session_snapshot["last_intent"],
            "has_category": bool(session_snapshot["last_category"]),
            "has_sku": bool(session_snapshot["last_sku"]),
        }

        self._info(
            request_id,
            "V7.start",
            tenant=tenant,
            channel=channel,
            session_present=bool(session_id and session_id != "unknown"),
            text_len=len(user_text),
            session_state=session_state,
        )

        try:
            # Executing unrelated tasks is outside a customer-facing sales agent,
            # even when a funded model could answer them. Do this before the LLM.
            if self._unrelated_task(user_text):
                return self._wrap_reply(request_id=request_id, t0=t0,
                    reply=f"I can answer questions about {self._business_label()}, but I can't carry out unrelated tasks here.",
                    intent='out_of_scope', plan=None, facts={}, entities={}, items=[])
            # Only answer a whole identity question from the public tenant name.
            if (re.fullmatch(r"[\w &'.,()-]{1,100}", self.business_name)
                    and re.fullmatch(r"(?:who (?:are you|do you work for|do you represent)|"
                                     r"(?:which|what) (?:business|company|shop|store) (?:is this|do you work for|do you represent)|"
                                     r"who (?:am i (?:speaking|talking) to|have i called))",
                                     ' '.join(user_text.lower().split()).rstrip('?.!'))):
                return self._wrap_reply(request_id=request_id, t0=t0,
                    reply=f"I'm the AI assistant for {self.business_name}.",
                    intent='store_info', plan=None, facts={'source': 'public_contact_detail'}, entities={}, items=[])
            if plain_requests.asks_if_ai(user_text):
                return self._wrap_reply(request_id=request_id, t0=t0,
                    reply=f"I'm an AI assistant for {self._business_label()}, not a person. I can help with {self._business_scope()}, "
                          "or pass a message to the team.",
                    intent='smalltalk', plan=None, facts={}, entities={}, items=[])
            from service.conversation_turns import reply as conversational_reply
            if channel == 'whatsapp':
                from service.conversation_turns import whatsapp_reply
                answer = whatsapp_reply(user_text, sess, self.tenant_key)
                if answer:
                    return self._wrap_reply(request_id=request_id, t0=t0, reply=answer,
                        intent='conversation', plan=None, facts={}, entities={}, items=[])
            casual = conversational_reply(user_text, sess.get('conversation_history'), sess.get('_memory_settings'),
                                          sess.setdefault('conversation_facts', {}),
                                          first_message=sess.get('conversation_first_message'))
            if casual:
                return self._wrap_reply(request_id=request_id, t0=t0, reply=casual,
                    intent='conversation', plan=None, facts={}, entities={}, items=[])
            if self._is_greeting(user_text):
                return self._wrap_reply(request_id=request_id, t0=t0,
                    reply=self._greeting_reply(),
                    intent='greeting', plan=None, facts={}, entities={}, items=[])
            if self._is_smalltalk(user_text):
                return self._wrap_reply(request_id=request_id, t0=t0,
                    reply=self._smalltalk_reply(user_text),
                    intent='smalltalk', plan=None, facts={}, entities={}, items=[])
            # A handoff is a real saved lead workflow, not a prose-only reply.
            contact = self._handoff_contact(user_text, sess)
            if contact and (self._has_pending_handoff(sess) or (
                    channel in {'web', 'test', 'whatsapp'} and plain_requests.leaves_contact(user_text))):
                return self._wrap_reply(request_id=request_id, t0=t0,
                    reply="Thanks, I’ve recorded those contact details for the team. You can add details about what you need.",
                    intent='handoff_contact_captured', plan=None,
                    facts={'handoff':{'contact_captured':True}}, entities=contact, items=[])
            conversion = self._conversion_action(user_text, channel)
            if conversion:
                action_type, reply_text = conversion
                return self._wrap_reply(
                    request_id=request_id, t0=t0, reply=reply_text,
                    intent=f"{action_type}_request", plan=None,
                    facts={}, entities={}, items=[],
                    actions=[{"type": action_type, "label": {
                        "consultation": "Book consultation", "quote": "Request quote",
                        "callback": "Request callback",
                    }[action_type]}],
                )

            # Explicit requests for a person reach the saved lead workflow.
            # Booking/quote requests above retain their configured action forms.
            if self._explicit_human_request(user_text):
                from service import subscriptions as _subs
                if _subs.internal_business(self.tenant_key):
                    from flask import current_app
                    from service.platform_offer_knowledge import public_destinations
                    contact_url = current_app.container.settings.BASE_URL.rstrip('/') + '/contact'
                    targets = public_destinations(self.tenant_key, self.website_destinations)
                    targets += [row for row in self.website_destinations
                                if row.get('enabled') and (row.get('id') == 'platform_contact' or row.get('url') == contact_url)]
                    actions = [{'type': 'navigate', 'label': row['label'], 'url': row['url']}
                               for row in targets if row.get('id') == 'platform_contact' or row.get('url') == contact_url][:1]
                    reply_text = (
                        'You can reach the Vertex Seven team using the Contact Vertex Seven button below, '
                        'or email info@vertex-seven.com (and support@vertex-seven.com for billing or account help).'
                        if actions else
                        'You can reach the Vertex Seven team by emailing info@vertex-seven.com '
                        '(or support@vertex-seven.com for billing or account help).'
                    )
                    return self._wrap_reply(request_id=request_id, t0=t0,
                        reply=reply_text, intent='human_handoff', plan=None,
                        facts={'source': 'platform_contact_handoff'}, entities={}, items=[], actions=actions)
                return self._wrap_reply(request_id=request_id, t0=t0,
                    reply=self._handoff_reply(), intent='human_handoff', plan=None,
                    facts={}, entities={}, items=[])

            # A standalone request for one public contact detail needs no retrieval.
            if channel in {'whatsapp', 'phone'} or (channel in {'web', 'test', 'email'} and not sess.get('conversation_history')):
                contact_detail = self._single_contact_detail(user_text)
                if contact_detail:
                    return self._wrap_reply(request_id=request_id, t0=t0, reply=contact_detail,
                        intent='store_info', plan=None, facts={'source': 'public_contact_detail'}, entities={}, items=[])

            # Current billing plans must not be compared as retail SKUs (where
            # a setup fee and a subscription can share a plan-name keyword).
            from service.platform_offer_knowledge import (
                automatic_buyer_response, automatic_plan_answer, public_destinations, public_plan_context,
            )
            platform_terms = public_plan_context(self.tenant_key)
            platform_history = sess.get('conversation_history')
            consultation = None
            spoken_answer = None
            use_adviser = False
            if platform_terms and channel in {'whatsapp', 'phone'}:
                from service.channel_sales import describes_problem
                from service.platform_offer_knowledge import channel_consultation, current_promotion_history
                platform_history = current_promotion_history(self.tenant_key, platform_history)
                depth = (sess.get('sales_agent') or {}).get('advice_turns', 0)
                if channel == 'phone':
                    from service.phone_general_question import consultation_turn, platform_turn
                    prior = (getattr(ctx, 'metadata', None) or {}).get('phone_prior')
                    if (sess.get('_memory_settings') or {}).get('enabled') is False:
                        prior = {}
                    consultation = consultation_turn(user_text, platform_history, depth, prior)
                    if not consultation:
                        spoken_answer = platform_turn(self.tenant_key, user_text, prior, platform_history, platform_terms)
                else:
                    consultation = channel_consultation(user_text, platform_history, depth)
                use_adviser = describes_problem(user_text, sess.get('sales_agent') or {})
            buyer_match = (spoken_answer, '') if spoken_answer else consultation
            if not buyer_match and not use_adviser:
                buyer_match = automatic_buyer_response(user_text, platform_terms, platform_history,
                                                       track_selection=channel in {'whatsapp', 'phone'},
                                                       whatsapp_buyer_fit=channel == 'whatsapp')
            if use_adviser:
                plan_answer = None
            elif buyer_match:
                plan_answer, target_dest_id = buyer_match
                if channel in {'web', 'test'} and target_dest_id == 'platform_plans':
                    # Keep the widget's full tariff breakdown for explicit comparisons.
                    plan_answer = automatic_plan_answer(user_text, platform_terms, platform_history) or plan_answer
            else:
                from service.public_faq_content import everyday_answer
                plan_answer = everyday_answer(user_text) if platform_terms else None
                target_dest_id = '' if plan_answer else 'platform_plans'
                plan_answer = plan_answer or automatic_plan_answer(user_text, platform_terms, platform_history)
            if plan_answer:
                if consultation:
                    sess['_advice_turns'] = min(depth + 1, 20)
                from flask import current_app
                origin = current_app.container.settings.BASE_URL.rstrip('/')
                destination_urls = {
                    'platform_plans': origin + '/#pricing',
                    'platform_plan_starter': origin + '/console/subscription?plan=starter',
                    'platform_plan_business': origin + '/console/subscription?plan=business',
                    'platform_plan_scale': origin + '/console/subscription?plan=scale',
                    'platform_apply': origin + '/console/?apply=1',
                    'platform_subscription': origin + '/console/subscription',
                    'platform_contact': origin + '/contact',
                    'platform_quote_example': origin + '/#enquiry-example',
                    'platform_credit_terms': origin + '/ai-usage-pricing',
                    'platform_demo': origin + '/#demo',
                }
                if channel == 'whatsapp' and target_dest_id.startswith(('platform_apply', 'platform_plan_')):
                    from service.buyer_scope import wants_application
                    from service.platform_offer_knowledge import _recent_buyer_questions
                    if not wants_application(user_text, _recent_buyer_questions(platform_history)):
                        target_dest_id = 'platform_plans'
                target_url = destination_urls.get(target_dest_id)
                targets = public_destinations(self.tenant_key, self.website_destinations)
                targets += [row for row in self.website_destinations if row.get('enabled')]
                actions = [{'type': 'navigate', 'label': row['label'], 'url': row['url']}
                           for row in targets if row.get('id') == target_dest_id or row.get('url') == target_url][:1]
                if target_dest_id == 'platform_apply':
                    from service.business_applications import settings
                    if not settings(public=True)['intake_enabled']:
                        plan_answer = 'Applications are closed right now. Please contact the team about availability.'
                        actions = []
                    elif not actions:
                        plan_answer += ' Ask the team for the application page.'
                if not target_dest_id and channel in {'web', 'test'} and 'per month' in plan_answer:
                    actions = [{'type': 'navigate', 'label': row['label'], 'url': row['url']}
                               for row in targets if row['id'] == 'platform_plans'][:1]
                return self._wrap_reply(request_id=request_id, t0=t0, reply=plan_answer,
                    intent='faq', plan=None, facts={'source':'current_platform_plans', 'destination':target_dest_id},
                    entities={}, items=[], actions=actions)

            # An exact owner answer outranks imported passages. Keep promotional,
            # payment, navigation and action requests on their existing policy paths.
            from service.faq_integrity import exact_routine_answer
            faq_text = user_text
            if channel in {'phone', 'whatsapp'}:
                faq_text = re.sub(r'^(?:hi|hey|hello|and|also|so|sorry)[, ]+|[, ]+please[?.!]*$', '',
                                  user_text, flags=re.I).rstrip('!.')
            curated = exact_routine_answer(user_text, self._optional_faq_rows)
            if not curated and faq_text != user_text:
                curated = exact_routine_answer(faq_text, self._optional_faq_rows)
            if curated:
                return self._wrap_reply(request_id=request_id, t0=t0, reply=curated,
                    intent='faq', plan=None, facts={'source':'owner_faq'}, entities={}, items=[])
            if channel in {'phone', 'whatsapp'} and not platform_terms:
                from service.phone_general_question import public_page, priced_service
                if channel == 'phone':
                    from service.phone_general_question import owner_turn
                    spoken_answer, details, service = owner_turn(self, user_text, sess)
                    if not spoken_answer and not service and (getattr(ctx, 'metadata', None) or {}).get('clarifying_price'):
                        service = priced_service(self, 'price of ' + user_text, None)
                    if spoken_answer:
                        return self._wrap_reply(request_id=request_id, t0=t0, reply=spoken_answer,
                            intent='faq', plan=None, facts={'source': 'phone_public_info', **details}, entities={}, items=[])
                else:
                    service = priced_service(self, user_text, session_snapshot.get('last_intent'))
                if service:
                    price = self.renderer._format_item_line(service, self._catalog_currency())
                    return self._wrap_reply(request_id=request_id, t0=t0, reply=price, intent='price_check',
                        plan=None, facts={'source': channel + '_service_price'},
                        entities={'sku': service.get('sku')}, items=[])
                page = public_page(user_text, self.website_destinations) if channel == 'phone' else None
                if page:
                    return self._wrap_reply(request_id=request_id, t0=t0, reply=page[0], intent='faq',
                        plan=None, facts={'source': 'phone_public_page', 'destination': page[1]['id']},
                        entities={}, items=[])
            if channel == 'whatsapp' or (channel in {'web', 'test'} and not platform_terms):
                from service.buyer_scope import requested_page, tenant_membership_reply
                page = requested_page(user_text, self.website_destinations, platform_history)
                if channel != 'whatsapp' and (not page or not page[1] or not re.search(
                        r'\b(?:book|booking|appointments?|services?|quote|estimate)\b', user_text, re.I)):
                    page = None
                if channel == 'whatsapp' and not page and not platform_terms:
                    page = tenant_membership_reply(user_text, platform_history, self._optional_faq_rows,
                                                   self.website_destinations)
                if page:
                    lead, target = page
                    actions = ([{'type': 'navigate', 'label': target['label'], 'url': target['url']}]
                               if target else [])
                    return self._wrap_reply(request_id=request_id, t0=t0, reply=lead, intent='faq',
                        plan=None, facts={'source':'approved_navigation' if target else 'tenant_public_reply'}, entities={}, items=[], actions=actions)

            # A numbered choice is already grounded in the last displayed list.
            # Resolve it before retrieval/model routing can change its meaning.
            if channel in {'whatsapp', 'phone'} and not platform_terms:
                from service.channel_sales import catalogue_choice
                quoted = catalogue_choice(self, user_text, sess)
                if quoted:
                    text, sku, chosen = quoted
                    return self._wrap_reply(request_id=request_id, t0=t0, reply=text, intent='price_check',
                        plan=None, facts={'source': 'channel_catalogue_price', 'chosen': chosen},
                        entities={'sku': sku}, items=[])
            selected = self._selected_product_from_session(user_text, sess)
            chosen_by_position = self._SELECTION_NUMBER.match(user_text) or plain_requests.ordinal(user_text) is not None
            if (chosen_by_position and not plain_requests.wants_detail(user_text) and selected
                    and selected.get('in_stock') is not False):
                return self._catalogue_price_reply(selected, session_snapshot, request_id=request_id, t0=t0)

            # A tenant can explicitly require an exact model before quoting a
            # make-only description. Do not guess a size or spend a model call
            # when the required detail is demonstrably absent.
            from service.vehicle_consultation import missing_model_question
            clarification = missing_model_question(user_text,self._optional_faq_rows)
            if clarification:
                return self._wrap_reply(request_id=request_id,t0=t0,reply=clarification,
                    intent='vehicle_model_clarify',plan=None,
                    facts={'source': 'vehicle_model_question'} if channel == 'phone' else {},entities={},items=[])

            from service.platform_offer_knowledge import private_code_answer
            private_answer = private_code_answer(user_text, self.tenant_key)
            if private_answer:
                return self._wrap_reply(request_id=request_id, t0=t0, reply=private_answer,
                    intent='faq', plan=None, facts={}, entities={}, items=[])
            # Standalone directory questions can use the published business facts
            # directly. Leave follow-ups and questions with extra conditions to
            # the grounded answer pipeline.
            if channel in {'web', 'test', 'whatsapp'} and not sess.get('conversation_history'):
                from service.faq_integrity import question_key
                key = question_key(user_text)
                if key in {'opening hours', 'business hours', 'what are your opening hours',
                           'what are your business hours', 'contact details', 'what are your contact details',
                           'what is your phone number', 'what is your email address'}:
                    directory = self.directory_answer(user_text)
                    if directory:
                        return self._wrap_reply(request_id=request_id, t0=t0, reply=directory,
                            intent='store_info', plan=None, facts={}, entities={}, items=[])
                if self.faq and key in {'do you have parking', 'is there parking', 'do you have free parking',
                                         'do you have wheelchair access', 'what payment methods do you accept',
                                         'do you accept cash', 'do you accept cards'}:
                    entry = next((row for row in self._optional_faq_rows()
                                  if question_key(str(row.get('q') or '')) == key), None)
                    if entry and isinstance(entry.get('a'), str) and not re.search(r'[{}]', entry['a']):
                        faq = {'question': entry['q'], 'answer': entry['a']}
                        return self._wrap_reply(request_id=request_id, t0=t0, reply=faq['answer'],
                            intent='faq', plan=None, facts={'faq': faq}, entities={}, items=[])
            # A funded, accounted answer takes precedence over keyword shortcuts.
            # The existing deterministic paths remain the no-credit/provider fallback.
            intelligent = self._grounded_answer(user_text, sess, channel=channel)
            if use_adviser:
                sess['_advice_turns'] = min(depth + 1, 20)
                if not intelligent:
                    advice = channel_consultation(user_text, platform_history, depth, problem=True)
                    return self._wrap_reply(request_id=request_id, t0=t0,
                        reply=advice[0],
                        intent='faq', plan=None, facts={'source': 'current_platform_plans'},
                        entities={}, items=[])
            if intelligent:
                return self._wrap_reply(
                    request_id=request_id, t0=t0, reply=intelligent['reply'] if isinstance(intelligent, dict) else intelligent,
                    intent="grounded_answer", plan=None,
                    facts={"source": "tenant_knowledge"}, entities={}, items=[],
                    actions=intelligent.get('actions', []) if isinstance(intelligent, dict) else [],
                    agent=intelligent.get('agent') if isinstance(intelligent, dict) else None,
                )

            if plain_requests.asks_for_instructions(user_text):
                return self._wrap_reply(request_id=request_id, t0=t0,
                    reply=f"I can't share how I'm set up, but I can help with {self._business_scope()}.",
                    intent='out_of_scope', plan=None, facts={}, entities={}, items=[])

            # A specific service enquiry is not permission to browse unrelated
            # stock or interpret the verb "offer" as a request for discounts.
            if not platform_terms and self._specific_service_question(user_text):
                from service.faq_integrity import question_key, safe_public_faqs
                for row in safe_public_faqs(self._optional_faq_rows()):
                    if question_key(row.get('q', '')) == question_key(user_text):
                        answer = row.get('a', '').strip()
                        if answer and not re.search(r'https?:|www\.|@|[<>{}]|\b(?:button|click|tap)\b', answer, re.I):
                            return self._wrap_reply(request_id=request_id, t0=t0, reply=answer, intent='faq',
                                plan=None, facts={'source': 'owner_faq'}, entities={}, items=[])
                contact = self._single_contact_detail('email address') or self._single_contact_detail('phone number')
                reply = "I can't confirm that service from the information I have. Please check with the team."
                if contact:
                    reply += ' ' + contact
                return self._wrap_reply(request_id=request_id, t0=t0, reply=reply, intent='faq',
                    plan=None, facts={'source': 'unconfirmed_service'}, entities={}, items=[])

            information = self._fallback_navigation_information(user_text, request_id=request_id)
            if information:
                return self._wrap_reply(request_id=request_id, t0=t0, reply=information,
                    intent='store_info', plan=None, facts={}, entities={}, items=[])

            from service.platform_offer_knowledge import public_knowledge, automatic_offer_answer
            offer_answer = automatic_offer_answer(user_text, public_knowledge(self.tenant_key))
            if offer_answer:
                return self._wrap_reply(request_id=request_id,t0=t0,reply=offer_answer,
                    intent='faq',plan=None,facts={'source':'current_platform_offer'},entities={},items=[])
            from service.platform_offer_knowledge import automatic_setup_answer
            setup_answer = automatic_setup_answer(user_text, self.tenant_key)
            if setup_answer:
                return self._wrap_reply(request_id=request_id,t0=t0,reply=setup_answer,
                    intent='faq',plan=None,facts={'source':'current_platform_promotions'},entities={},items=[])

            # 0.9) Explicit human handoff and voluntary contact details.
            contact = self._handoff_contact(user_text, session_snapshot)
            if contact and self._has_pending_handoff(session_snapshot):
                plan = self._simple_plan("handoff_contact_captured", "HUMAN_HANDOFF", session_snapshot)
                reply_text = (
                    "Thanks, I’ve recorded those contact details for the team. "
                    "You can add any details about what you need that would help them."
                )
                return self._wrap_reply(
                    request_id=request_id,
                    t0=t0,
                    reply=reply_text,
                    intent="handoff_contact_captured",
                    plan=plan,
                    facts={"handoff": {"contact_captured": True}},
                    entities=contact,
                    items=[],
                )

            # Account-support intent must not inherit a previous shopping
            # category or become another recommendation list.
            support_request = bool(re.search(r"\b(?:cancel|cancellation|unsubscribe|refund|complaint)\b", user_text, re.I))
            problem = plain_requests.reports_problem(user_text)
            if support_request or problem:
                faq = self._find_faq(user_text, session_snapshot, request_id=request_id)
                if faq and (re.search(r"\b(?:cancel|cancellation|unsubscribe|refund|complaint)\b", faq.get('question', ''), re.I)
                            or problem and plain_requests.reports_problem(faq.get('question', ''))):
                    plan = self._simple_plan("faq", "FAQ_LOOKUP", session_snapshot)
                    facts = {"faq": faq}
                    reply_text = self.renderer.render(user_text=user_text, plan=plan, facts=facts, session=session_snapshot)
                    return self._wrap_reply(request_id=request_id, t0=t0, reply=reply_text,
                                            intent="faq", plan=plan, facts=facts, entities={}, items=[])
            if support_request or problem or self._requests_handoff(user_text):
                plan = self._simple_plan("human_handoff", "HUMAN_HANDOFF", session_snapshot)
                reply_text = (backup_answers.unsure(self) if backup_answers.asks_policy(user_text)
                              else backup_answers.apology(user_text) + self._handoff_reply())
                return self._wrap_reply(
                    request_id=request_id,
                    t0=t0,
                    reply=reply_text,
                    intent="human_handoff",
                    plan=plan,
                    facts={},
                    entities={},
                    items=[],
                )

            # "Offer" can describe a service, rather than a promotion. An
            # exact owner-maintained FAQ can answer that availability question.
            # Current prices, stock, delivery and promotions retain their paths.
            if (re.search(r"\b(?:do|can|could)\s+you\s+offer\b", user_text, re.I)
                    and not self._PRICE_REQUEST.search(user_text)
                    and not re.search(
                        r"\b(?:stock|available|delivery|shipping|collection|pick[ -]?up|"
                        r"offers|deals?|discounts?|promotions?|sales?|specials?|bogo|coupons?)\b",
                        user_text, re.I)):
                service_faq = self._find_faq(user_text, session_snapshot, request_id=request_id)
                if (service_faq and self._normalize_text(service_faq["question"])
                        == self._normalize_text(user_text)):
                    plan = self._simple_plan("faq", "FAQ_LOOKUP", session_snapshot)
                    facts = {"faq": service_faq}
                    reply_text = self.renderer.render(
                        user_text=user_text, plan=plan, facts=facts, session=session_snapshot)
                    return self._wrap_reply(
                        request_id=request_id, t0=t0, reply=reply_text, intent="faq",
                        plan=plan, facts=facts, entities={}, items=[],
                    )

            offers = self._current_offers(user_text)
            if offers is not None:
                plan = self._simple_plan("offers", "SHOW_OFFERS", session_snapshot)
                facts = {"offers": offers}
                reply_text = self.renderer.render(user_text=user_text, plan=plan, facts=facts, session=session_snapshot)
                platform_answer = automatic_setup_answer(user_text, self.tenant_key, all_offers=True)
                if platform_answer:
                    reply_text = platform_answer + ('\n\n'+reply_text if offers.get('items') else '')
                return self._wrap_reply(
                    request_id=request_id,
                    t0=t0,
                    reply=reply_text,
                    intent="offers",
                    plan=plan,
                    facts=facts,
                    entities={"product_sku": offers.get("matched_product_sku")} if offers.get("matched_product_sku") else {},
                    items=[],
                )

            comparison_items = self._comparison_items(user_text, request_id=request_id)
            if comparison_items is not None:
                plan = self._simple_plan("compare_products", "COMPARE_PRODUCTS", session_snapshot)
                facts = {
                    "comparison": {"items": comparison_items},
                    "items": comparison_items,
                    "currency": self._catalog_currency(),
                }
                reply_text = self.renderer.render(user_text=user_text, plan=plan, facts=facts, session=session_snapshot)
                return self._wrap_reply(
                    request_id=request_id,
                    t0=t0,
                    reply=reply_text,
                    intent="compare_products",
                    plan=plan,
                    facts=facts,
                    entities={"comparison_skus": [item.get("sku") for item in comparison_items]},
                    items=comparison_items,
                )

            selected_product = self._selected_product_from_session(user_text, sess)
            price_product = selected_product or self._price_product_in_text(user_text)
            if price_product and price_product.get("in_stock") is not False:
                return self._catalogue_price_reply(price_product, session_snapshot, request_id=request_id,
                                                   t0=t0)

            unavailable_product = (
                price_product if price_product and price_product.get("in_stock") is False
                else self._unavailable_product_in_text(user_text)
            )
            if unavailable_product:
                alternatives = self._in_stock_alternatives(unavailable_product)
                plan = self._simple_plan("unavailable_product", "SHOW_ALTERNATIVES", session_snapshot)
                facts = {
                    "unavailable_product": unavailable_product,
                    "items": alternatives,
                    "currency": self._catalog_currency(),
                }
                reply_text = self.renderer.render(user_text=user_text, plan=plan, facts=facts, session=session_snapshot)
                return self._wrap_reply(
                    request_id=request_id,
                    t0=t0,
                    reply=reply_text,
                    intent="unavailable_product",
                    plan=plan,
                    facts=facts,
                    entities={
                        "product_sku": unavailable_product.get("sku"),
                        "alternative_skus": [item.get("sku") for item in alternatives],
                    },
                    items=alternatives,
                )

            store_info = self._store_info_answer(user_text)
            if not store_info:
                store_info = self._delivery_information_answer(user_text)
            if store_info:
                plan = self._simple_plan("store_info", "STORE_INFO", session_snapshot)
                facts = {"store_info": {"answer": store_info}}
                reply_text = self.renderer.render(user_text=user_text, plan=plan, facts=facts, session=session_snapshot)
                return self._wrap_reply(
                    request_id=request_id,
                    t0=t0,
                    reply=reply_text,
                    intent="store_info",
                    plan=plan,
                    facts=facts,
                    entities={},
                    items=[],
                )

            # 1) Branch / delivery questions
            if self._looks_like_branch_or_delivery_question(user_text):
                extracted_pc = self._extract_postcode(user_text)
                pc = extracted_pc or session_snapshot.get("postcode")

                if not pc:
                    reply_text = "What’s your postcode? I’ll check delivery and your nearest branch."
                    plan = {
                        "intent": "check_delivery",
                        "action": "CHECK_DELIVERY",
                        "category": None,
                        "product_name": None,
                        "postcode": None,
                        "sku": None,
                        "handoff_channel": None,
                        "needs_clarification": True,
                        "clarification_question": "What’s your postcode?",
                        "meta": {"max_items": 0},
                    }
                    return self._wrap_reply(
                        request_id=request_id,
                        t0=t0,
                        reply=reply_text,
                        intent="check_delivery_needs_postcode",
                        plan=plan,
                        facts={},
                        entities={},
                        items=[],
                    )

                plan = {
                    "intent": "check_delivery",
                    "action": "CHECK_DELIVERY",
                    "category": None,
                    "product_name": None,
                    "postcode": pc,
                    "sku": None,
                    "handoff_channel": None,
                    "needs_clarification": False,
                    "clarification_question": "",
                    "meta": {"max_items": 0},
                }
                facts = self._execute_plan(plan, user_text, session_snapshot, request_id=request_id)
                reply_text = self.renderer.render(user_text=user_text, plan=plan, facts=facts, session=session_snapshot)

                return self._wrap_reply(
                    request_id=request_id,
                    t0=t0,
                    reply=reply_text,
                    intent="check_delivery",
                    plan=plan,
                    facts=facts,
                    entities=self._entities_from_plan(plan),
                    items=facts.get("items") or [],
                )

            # 2) Postcode-only => delivery
            extracted_pc = self._extract_postcode(user_text)
            if extracted_pc:
                plan = {
                    "intent": "check_delivery",
                    "action": "CHECK_DELIVERY",
                    "category": None,
                    "product_name": None,
                    "postcode": extracted_pc,
                    "sku": None,
                    "handoff_channel": None,
                    "needs_clarification": False,
                    "clarification_question": "",
                    "meta": {"max_items": 0},
                }
                facts = self._execute_plan(plan, user_text, session_snapshot, request_id=request_id)
                reply_text = self.renderer.render(user_text=user_text, plan=plan, facts=facts, session=session_snapshot)

                return self._wrap_reply(
                    request_id=request_id,
                    t0=t0,
                    reply=reply_text,
                    intent="check_delivery",
                    plan=plan,
                    facts=facts,
                    entities=self._entities_from_plan(plan),
                    items=facts.get("items") or [],
                )

            # 3) Heuristic plan only if product-ish
            plan: Optional[Dict[str, Any]] = None
            plan_from_heuristic = False
            product_query = self._looks_like_product_query(user_text)
            faq = self._find_faq(user_text, session_snapshot, request_id=request_id)
            # Named catalog prices and unavailable items were resolved above.
            # An exact FAQ may still describe pricing for a non-catalog service.
            sales_data_request = bool(re.search(
                r'\b(?:stock|delivery|shipping|collection|pick[ -]?up|offers|deals?|discounts?|promotions?|coupons?)\b',
                user_text, re.I,
            ) or (self._PRICE_REQUEST.search(user_text)
                  and re.search(r"\b(?:do|can|could)\s+you\s+offer\b", user_text, re.I)))
            exact_faq = bool(faq and not sales_data_request
                             and self._normalize_text(faq['question']) == self._normalize_text(user_text))
            if faq and (exact_faq or not (product_query and self._is_explicit_shopping_request(user_text))):
                plan = self._simple_plan("faq", "FAQ_LOOKUP", session_snapshot)
                facts = {"faq": faq}
                reply_text = self.renderer.render(user_text=user_text, plan=plan, facts=facts, session=session_snapshot)
                return self._wrap_reply(
                    request_id=request_id,
                    t0=t0,
                    reply=reply_text,
                    intent="faq",
                    plan=plan,
                    facts=facts,
                    entities={},
                    items=[],
                )

            # Specific customer actions and authoritative price/FAQ answers take
            # precedence over a generic offering-name match.
            if self.business_core:
                selected_ids = self._selected_generic_offering_ids(user_text, sess)
                generic = self.business_core.answer_details(user_text, selected_ids=selected_ids)
                if generic:
                    return self._wrap_generic_reply(generic, request_id=request_id, t0=t0)

            if not re.search(r"\b(price|cost|stock|available|book|schedule|order|buy|purchase|deliver|delivery)\b",
                             user_text, re.I):
                website_answer = self._answer_from_website(user_text)
                if website_answer:
                    return self._wrap_reply(
                        request_id=request_id, t0=t0, reply=website_answer,
                        intent="website_answer", plan=None,
                        facts={"source": "imported_website"}, entities={}, items=[],
                    )

            if (self.catalog and session_snapshot.get('last_intent') and sess.get('last_items_source') != 'business_core'
                    and (plain_requests.means_last_product(user_text) or plain_requests.ordinal(user_text) is not None)):
                item = self._last_named_product(sess)
                if item:
                    return self._catalogue_price_reply(item, session_snapshot, request_id=request_id, t0=t0)
                singular = offering_terms(self.sales_playbook)[0]
                return self._wrap_reply(request_id=request_id, t0=t0,
                    reply=f"Which {singular} do you mean? Tell me its name and I'll check.",
                    intent='product_clarify', plan=None, facts={}, entities={}, items=[])

            # Short conversational turns, after every saved answer has had its chance.
            everyday = backup_answers.everyday(self, user_text, sess)
            if everyday:
                return self._wrap_reply(request_id=request_id, t0=t0, reply=everyday.text,
                    intent=everyday.intent, plan=None, items=[],
                    facts={} if everyday.item else {'source': 'backup_answer'},
                    entities={'sku': everyday.item.get('sku'), 'product_name': everyday.item.get('name')}
                    if everyday.item else {})

            if product_query:
                plan = self._heuristic_plan(user_text, request_id=request_id)
                plan_from_heuristic = bool(plan)

            # Tenant FAQs and imported facts can cover otherwise unrelated topics.
            if not plan and self._looks_out_of_scope(user_text):
                reply_text = f"I can help with questions about {self._business_scope()}."
                safe_plan = self._simple_plan("out_of_scope", "SMALLTALK_REPLY", session_snapshot)
                return self._wrap_reply(
                    request_id=request_id,
                    t0=t0,
                    reply=reply_text,
                    intent="out_of_scope",
                    plan=safe_plan,
                    facts={},
                    entities=self._entities_from_plan(safe_plan),
                    items=[],
                )

            # 4) Otherwise brain
            if not plan:
                plan = self._safe_plan(user_text=user_text, session=session_snapshot, request_id=request_id)
                plan = self._normalize_plan(plan, user_text=user_text)

            intent_norm = (plan.get("intent") or "unknown").strip().lower()
            action_norm = (plan.get("action") or "").strip().upper()

            # 5) Respect brain smalltalk
            if intent_norm == "smalltalk" or action_norm == "SMALLTALK_REPLY":
                reply_text = self._smalltalk_reply(user_text)
                safe_plan = self._simple_plan("smalltalk", "SMALLTALK_REPLY", session_snapshot)
                return self._wrap_reply(
                    request_id=request_id,
                    t0=t0,
                    reply=reply_text,
                    intent="smalltalk",
                    plan=safe_plan,
                    facts={},
                    entities=self._entities_from_plan(safe_plan),
                    items=[],
                )

            # 6) Unknown but not product-ish
            focused_clarifier = bool(plan.get('needs_clarification') and
                                     self.renderer._safe_clarification_question(plan.get('clarification_question'))
                                     # The stock opening question says nothing about what was asked.
                                     and plan.get('clarification_question') not in {
                                         self._opening_question(), self.renderer._discovery_question()})
            missing = plain_requests.unlisted_product(user_text) if intent_norm == 'unknown' else ''
            if missing and self._catalog_categories() and not self._looks_like_product_query(user_text):
                return self._wrap_reply(request_id=request_id, t0=t0,
                    reply=f"I couldn't find {missing} in our catalogue. {self._opening_question()}",
                    intent='product_not_found', plan=None, facts={}, entities={}, items=[])
            if intent_norm == "unknown" and not focused_clarifier and not self._looks_like_product_query(user_text):
                reply_text = backup_answers.fallback(self, user_text)
                safe_plan = self._simple_plan("unknown", "DO_NOTHING", session_snapshot)
                return self._wrap_reply(
                    request_id=request_id,
                    t0=t0,
                    reply=reply_text,
                    intent="unknown",
                    plan=safe_plan,
                    facts={"source": "backup_answer"},
                    entities=self._entities_from_plan(safe_plan),
                    items=[],
                )

            # Model wording selects an offering only after a current public
            # name lookup. The model cannot invent its price or terms.
            native = self._planned_generic_offering(plan)
            if native:
                return self._wrap_generic_reply(native, request_id=request_id, t0=t0, plan=plan)

            # 7) Execute
            facts = self._execute_plan(plan, user_text, session_snapshot, request_id=request_id)

            # 8) Retry if empty search
            if (plan.get("action") or "").strip().upper() == "SEARCH_PRODUCTS":
                if not (facts.get("items") or []):
                    nearest = self._nearest_above_limit(plan, request_id=request_id)
                    if nearest:
                        return self._wrap_reply(request_id=request_id, t0=t0, reply=nearest[0],
                            intent=plan.get('intent'), plan=plan, facts={**facts, 'items': [nearest[1]]},
                            entities=self._entities_from_plan(plan), items=[nearest[1]])
                    retry = self._retry_search_if_worth_it(plan, user_text=user_text, request_id=request_id)
                    if retry is not None:
                        facts["items"] = retry
                    elif backup_answers.is_question(user_text) and not plain_requests.unlisted_product(user_text) and (
                            plan.get('meta') or {}).get('max_price') is None:
                        # "Do you price match?" is a question, not a missing product.
                        return self._wrap_reply(request_id=request_id, t0=t0, reply=backup_answers.unsure(self),
                            intent='unknown', plan=None, facts={'source': 'backup_answer'}, entities={}, items=[])

            if (plan_from_heuristic and not facts.get('items') and self.business_core
                    and self.business_core.public_context()['offerings']):
                # One semantic fallback after a real catalog miss; successful
                # catalog searches keep their existing local response path.
                semantic_plan = self._normalize_plan(
                    self._safe_plan(user_text, session_snapshot, request_id), user_text,
                )
                native = self._planned_generic_offering(semantic_plan)
                if native:
                    return self._wrap_generic_reply(native, request_id=request_id, t0=t0, plan=semantic_plan)
                if (semantic_plan.get('needs_clarification')
                        and self.renderer._safe_clarification_question(semantic_plan.get('clarification_question'))):
                    plan, facts = semantic_plan, {}

            reply_text = self.renderer.render(user_text=user_text, plan=plan, facts=facts, session=session_snapshot)

            return self._wrap_reply(
                request_id=request_id,
                t0=t0,
                reply=reply_text,
                intent=plan.get("intent"),
                plan=plan,
                facts=facts,
                entities=self._entities_from_plan(plan),
                items=facts.get("items") or [],
            )

        except Exception as e:
            dt_ms = int((time.perf_counter() - t0) * 1000)
            self._exc(request_id, "V7.handle_crash", err=str(e), latency_ms=dt_ms)
            return {
                "reply": "Sorry — I had a technical issue. Please try again.",
                "mode": "v7",
                "intent": "system_error",
                "entities": {},
                "facts": {},
                "ui": {"has_catalog": False, "catalog_items": []},
                "meta": {"request_id": request_id, "latency_ms": dt_ms, "error": "handler_v7_crash"},
            }

    # ------------------------------------------------------------------
    # Local replies
    # ------------------------------------------------------------------

    def _smalltalk_reply(self, user_text: str) -> str:
        t = self._clean_text(user_text)

        if any(x in t for x in ("ai", "bot", "real", "who are you", "where is the ai", "were is the ai")):
            return f"Yes - I'm an AI-powered {self._assistant_label()}. I can help with {self._business_scope()}."

        if "help" in t:
            return f"Sure - tell me what you need. I can help with {self._business_scope()}."

        if any(x in t for x in ("how are you", "how r u", "hru", "whats up", "what's up")):
            return f"I'm ready to help with {self._business_scope()}."

        return f"I'm the {self._assistant_label()}. Ask me about {self._business_scope()}."

    def _grounded_answer(self, question: str, session: Dict[str, Any], *, channel: str = 'web') -> Optional[Dict[str, Any]]:
        from service.platform_offer_knowledge import private_code_answer, current_promotion_history, current_promotion_knowledge
        private_answer = private_code_answer(question, self.tenant_key)
        if private_answer:
            return {'reply': private_answer}
        from service.chat_diagnostics import emit
        retrieval_started = time.perf_counter()
        from service.grounded_conversation import answer
        client = getattr(self.rewriter, '_client', None)
        if client is None:
            return None
        knowledge = {"business": {key: value for key, value in self.sales_context.items() if key != 'business_core'}}
        from service.platform_offer_knowledge import public_knowledge, public_plan_context, public_setup_policy, automatic_offer_answer
        live_offer = public_knowledge(self.tenant_key)
        plan_context = public_plan_context(self.tenant_key)
        from service.plan_catalog import public_plans
        billing_plans = public_plans() if plan_context else []
        if plan_context:
            knowledge['business']['subscription_plans'] = plan_context
            if channel in {'phone', 'whatsapp'}:
                # Scenario ranking drops the full tariff. Preserve the channel facts
                # the assistant needs to explain a relevant use case.
                knowledge['business']['channel_availability'] = plan_context['channel_availability']
            knowledge['policy:platform_setup'] = public_setup_policy(self.tenant_key)
        from service.website_knowledge import relevant_passages
        history = current_promotion_history(self.tenant_key, session.get('conversation_history', []))
        previous = session.get('sales_agent') if isinstance(session.get('sales_agent'),dict) else {}
        previous = previous if current_promotion_history(self.tenant_key, [previous]) else {}
        from service.conversation_memory import relevant_customer_facts
        older_facts = relevant_customer_facts(session.get('conversation_customer_facts'), question, history,
                                              previous.get('retired_requirements') or [])
        previous_ids = (previous['last_offering_ids'] if 'last_offering_ids' in previous
                        else previous.get('offering_ids', []))
        previous_ids = previous_ids[:3] if isinstance(previous_ids,list) else []
        selected_id = previous.get('selected_offering_id')
        remembered = ([selected_id] if isinstance(selected_id,str) else []) + previous_ids
        # Start with the current question. Old assistant replies used to swamp
        # a new policy question with the previous product/pricing vocabulary.
        pages = self._optional_source('website_retrieval',
            lambda: relevant_passages(self.website_knowledge, question, limit=6), [])
        follow_up = len(re.findall(r'\w+', question)) <= 10 and bool(re.search(
            r'\b(?:it|its|my|they|them|their|that|those|one|ones|option|first|second|third|'
            r'cheaper|else|instead|difference|'
            r'eso|esa|ellos|ellas|primero|segundo|tercero|cela|celui|celle|premier|deuxième|troisième|'
            r'هذا|ذلك|تلك|الأول|الثاني|الثالث)\b|^\s*[1-3١-٣]\s*[.)]?\s*$', question, re.I))
        last_assistant = next((str(row.get('content', '')) for row in reversed(history)
            if isinstance(row, dict) and row.get('role') == 'assistant'), '') if isinstance(history, list) else ''
        clarification_reply = (len(re.findall(r'\w+', question)) <= 10
            and '?' not in question and '؟' not in question
            and (previous.get('next_action') in {'ask_clarification', 'ask_qualification_question'}
                 or '?' in last_assistant or '؟' in last_assistant)
            and not re.search(r'\b(?:cancel\w*|refund\w*|complain\w*|privacy|policy|policies|'
                              r'account|login|password|opening|hours)\b', question, re.I))
        # A bare answer to our own clarification (for example a car model)
        # still needs the customer's preceding service request for retrieval.
        follow_up = follow_up or clarification_reply
        from service.channel_sales import CHANNELS, continues_sale, prior_constraints
        if channel in CHANNELS:
            follow_up = follow_up or continues_sale(question, previous, history)
            if (follow_up and session.get('last_intent') == 'price_check'
                    and isinstance(session.get('last_sku'), str)):
                remembered.insert(0, 'product:' + session['last_sku'])
            constraints = prior_constraints(session.get('conversation_customer_facts'), question, history, previous)
            older_facts = list(dict.fromkeys([*constraints, *older_facts]))[:2]
        faq_question = question
        if follow_up and isinstance(history, list):
            customer_context = [str(row.get('content', ''))[:400]
                for row in history[-4:] if isinstance(row, dict) and row.get('role') == 'user']
            statements = current_promotion_history(self.tenant_key, session.get('conversation_customer_statements', []))
            if isinstance(statements,list):
                customer_context += [row[:180] for row in statements[-2:] if isinstance(row,str)]
            if channel in CHANNELS:
                customer_context += [row for row in previous.get('requirements', [])[-3:] if isinstance(row, str)]
            query = question + ' ' + ' '.join(dict.fromkeys(customer_context))
            faq_question = query
            for page in self._optional_source('website_followup',
                    lambda: relevant_passages(self.website_knowledge, query, limit=6), []):
                if len(pages) < 6 and page not in pages:
                    pages.append(page)
        if live_offer and (automatic_offer_answer(faq_question, live_offer)
                or re.search(r'\b(?:offers|deals?|discounts?|promotions?|coupons?)\b', faq_question, re.I)):
            knowledge['current_platform_offer'] = live_offer
        for index, page in enumerate(pages):
            knowledge[f'website:{index}'] = page
        if self.faq:
            for index, row in enumerate(self._optional_faq_rows(faq_question)):
                if isinstance(row, dict) and row.get('active') is not False and row.get('public') is not False:
                    raw_answer = row.get('a')
                    knowledge[f'matched_faq:{index}'] = {'question': str(row.get('q') or '')[:500],
                                                       'answer': str(raw_answer or '')[:2000],
                                                       'answer_complete': isinstance(raw_answer, str)
                                                       and bool(raw_answer.strip()) and len(raw_answer) <= 2000}
        if self.business_core:
            core = self._optional_source('business_core_retrieval', lambda: self.business_core.public_context(
                query=faq_question, selected_ids=[key[len('offering:'):] for key in remembered
                              if isinstance(key,str) and key.startswith('offering:')]), {})
            knowledge['business_core'] = {**core, **{key: core[key][:limit]
                if isinstance(core.get(key), list) else []
                for key, limit in (('offerings', 12), ('locations', 8), ('business_rules', 8))}}
            for offering in knowledge['business_core'].get('offerings', []):
                if isinstance(offering, dict) and isinstance(offering.get('id'), str):
                    knowledge['offering:'+offering['id']] = offering
        if self.catalog:
            from retrieval.catalog_store import CatalogStore
            catalog = (self._optional_source('catalog_snapshot', self.catalog.snapshot, None)
                       if isinstance(self.catalog, CatalogStore) else self.catalog)
        else:
            catalog = None
        alternative_ids = []
        if catalog:
            items = []
            from service.agent_knowledge import size_variant_family
            searched_families = set()
            catalogue_needed = bool(follow_up or self._exact_catalog_item_in_text(question, catalog=catalog)
                                    or self._looks_like_product_query(question, catalog=catalog))
            for source_id in dict.fromkeys(value for value in remembered if isinstance(value,str)):
                if source_id.startswith('product:'):
                    item = self._optional_source('catalog_selection',
                        lambda: catalog.get_item_by_sku(source_id[len('product:'):]), None)
                    if item:
                        items.append(item)
                        family = size_variant_family(item.get('name'))
                        if catalogue_needed and family and family.casefold() not in searched_families:
                            searched_families.add(family.casefold())
                            items += self._optional_source('catalog_variants',
                                lambda: catalog.search(text=family,limit=9), [])
            if channel in CHANNELS and items and not billing_plans:
                from service.channel_sales import sales_focus, lower_cost_options
                if sales_focus(question, previous) == 'check_lower_cost_fit_and_tradeoff':
                    options = self._optional_source('lower_cost_options',
                        lambda: lower_cost_options(catalog, items[0]), [])
                    items.extend(options)
                    alternative_ids = ['product:' + str(item.get('sku')) for item in options]
                    catalogue_needed = True
            if catalogue_needed:
                matching = self._optional_source('catalog_search', lambda: catalog.search(text=faq_question, limit=12), [])
                items += matching
                broad = bool(re.search(r'\b(?:all|every|catalogue|catalog|everything|range|selection|browse|sell|offer)\b',
                                       question, re.I))
                if broad or not matching:
                    items += self._optional_source('catalog_preview', catalog.list_all_items, [])[:40]
            for sku in (session.get('last_items') or [])[:12]:
                item = self._optional_source('catalog_selection', lambda: catalog.get_item_by_sku(sku), None)
                if item:
                    items.append(item)
            currency = self._optional_source('catalog_currency', catalog.currency, '')
            for item in items:
                if not isinstance(item, dict) or item.get('active') is False or item.get('public') is False:
                    continue
                sku = str(item.get('sku') or '')[:120]
                if sku:
                    facts = _public_product_facts(item, currency)
                    if not currency or (not catalogue_needed and selected_id != 'product:'+sku):
                        # A missing currency is not permission to assume GBP.
                        facts.pop('price', None)
                    if billing_plans and currency == 'GBP':
                        unit = str(facts.get('unit') or '').strip().lower()
                        component = {'month': 'monthly_pence', 'one-time setup': 'setup_pence',
                                     'one-time assistance': 'setup_pence',
                                     'optional one-time assistance': 'setup_pence'}.get(unit)
                        for billing in billing_plans if component else []:
                            if (facts.get('price') == billing[component] / 100
                                    and re.search(r'\b' + re.escape(billing['name']) + r'\b',
                                                  str(facts.get('name') or ''), re.I)):
                                facts['billing_name'] = billing['name']
                                break
                    knowledge['product:' + sku] = facts
        if self.faq:
            rows = self._optional_faq_rows()[:120]
            from service.agent_knowledge import relevance
            matched_ids = {id(row) for row in rows if isinstance(row, dict) and relevance(
                {'question': row.get('q'), 'answer': row.get('a'), 'tags': row.get('tags')}, faq_question) > 0}
            # No lexical evidence calls for the broader fallback. On focused
            # turns keep matching FAQs plus pricing/inspection conditions for
            # catalogue questions, preserving complete statement text.
            price_rule_ids = {id(row) for row in rows if isinstance(row, dict) and re.search(
                r'\b(?:pricing|prices?|estimates?|quotes?|inspection|deposits?|fees?|minimum)\b',
                str(row.get('q') or '')+' '+' '.join(row.get('tags') or []), re.I)} if matched_ids and catalog and catalogue_needed else set()
            matched_faq_pairs = {
                (value.get('question'), value.get('answer'))
                for key, value in knowledge.items()
                if key.startswith('matched_faq:') and isinstance(value, dict)
            }
            for index, row in enumerate(rows):
                if matched_ids and id(row) not in matched_ids and id(row) not in price_rule_ids:
                    continue
                if isinstance(row, dict) and row.get('active') is not False and row.get('public') is not False:
                    raw_answer = row.get('a')
                    q_text = str(row.get('q') or '')[:500]
                    a_text = str(raw_answer or '')[:2000]
                    if (q_text, a_text) in matched_faq_pairs:
                        # One public FAQ must not have two citation/statement IDs.
                        # Mirrored IDs caused otherwise valid provider selections
                        # to fail the cited-statement consistency check.
                        continue
                    knowledge[f'faq:{index}'] = {'question': q_text,
                                               'answer': a_text,
                                               'answer_complete': isinstance(raw_answer, str)
                                               and bool(raw_answer.strip()) and len(raw_answer) <= 2000}
        if self.policy:
            def delivery_knowledge():
                delivery = {'notes': self.policy.delivery_notes(), 'notices': self.policy.service_notices()}
                postcode = self._extract_postcode(question) or session.get('postcode')
                if postcode:
                    delivery['matching_rule'] = self.policy.delivery_rule_for(postcode)
                    delivery['notices'] = self.policy.service_notices(postcode=postcode)
                    summary = self.policy.delivery_summary(postcode)
                    rule = delivery['matching_rule'] or {}
                    parts = [f'Delivery information for {postcode}: ' +
                             (summary or 'The available rules do not establish delivery terms for this postcode.')]
                    parts += [str(value).strip() for value in (rule.get('notes'), delivery['notes'])
                              if isinstance(value, str) and value.strip()]
                    parts += delivery['notices']
                    delivery['statement'] = '\n'.join(parts)
                return delivery
            delivery = self._optional_source('delivery_retrieval', delivery_knowledge, {})
            if delivery:
                knowledge['delivery'] = delivery
        if self.geo:
            for index, branch in enumerate(self._optional_source('branch_retrieval', self.geo.branches, [])[:20]):
                if isinstance(branch, dict) and branch.get('active') is not False:
                    knowledge[f'branch:{index}'] = {key: branch[key] for key in
                        ('name', 'address', 'postcode', 'hours', 'phone', 'url') if key in branch}
        if self.offers:
            for index, offer in enumerate(self._optional_source('offer_retrieval', self.offers.active, [])[:12]):
                if isinstance(offer, dict):
                    public_offer = {key: offer[key] for key in
                        ('title', 'description', 'sku', 'price', 'currency', 'start_date', 'end_date', 'terms',
                         'id', 'deal_type', 'discount_type', 'discount_value', 'product_skus', 'code',
                         'starts_on', 'ends_on') if key in offer}
                    from service.offer_metrics import deal_terms
                    terms = deal_terms(offer)
                    if terms:
                        public_offer['terms'] = terms
                    knowledge[f'offer:{index}'] = public_offer
        from service.channel_intelligence import navigation_targets
        destinations = navigation_targets(self, self.tenant_key)
        selected = []
        agent_state = {}
        allowed_actions = [action for action in ('consultation', 'quote', 'callback')
                           if channel == 'web' and isinstance(self.sales_actions.get(action), dict)
                           and self.sales_actions[action].get('enabled') is True]
        module_state = {}
        if self.module_storage is not None and allowed_actions:
            from service.agent_modules import decisions
            requested_modules = [*allowed_actions, *(['booking_management'] if 'consultation' in allowed_actions else [])]
            module_state = decisions(self.module_storage, self.tenant_key, requested_modules)
            allowed_actions = [name for name in allowed_actions if module_state[name]['allowed']]
        management_allowed = True
        if 'booking_management' in module_state:
            management_allowed = module_state['booking_management']['allowed']
        if ('consultation' in allowed_actions
                and management_allowed
                and self.sales_actions['consultation'].get('manage_bookings') is True):
            from service.grounded_statements import request_facts
            knowledge.update(request_facts(allowed_actions, native_booking_management=True))
        emit('chat_phase', phase='knowledge_retrieval', outcome='completed', knowledge_count=len(knowledge),
             elapsed_ms=round((time.perf_counter()-retrieval_started)*1000, 2))
        from service.platform_offer_knowledge import (
            enforce_platform_reply, sanitize_platform_knowledge,
        )
        knowledge = current_promotion_knowledge(self.tenant_key, knowledge)
        knowledge, safe_playbook = sanitize_platform_knowledge(self.tenant_key, knowledge, self.sales_playbook)
        older_facts = current_promotion_history(self.tenant_key, older_facts)
        destinations = current_promotion_history(self.tenant_key, destinations)
        from service.model_settings import default_model
        text = answer(client, getattr(self.rewriter, '_model', None) or default_model(), question,
                      knowledge, history, self.renderer.tone_style,
                      destinations=destinations, selected_links=selected if channel in {'web', 'test'} else None,
                      allowed_actions=allowed_actions,
                      retrieval_question=faq_question,
                      **({'alternative_ids': alternative_ids} if alternative_ids else {}),
                      response_channel=channel,
                      memory_settings=session.get('_memory_settings'),
                      agent_context={'playbook':current_promotion_knowledge(self.tenant_key, {'playbook':safe_playbook}).get('playbook', {}),'previous_agent':previous,
                                     'customer_statements': current_promotion_history(self.tenant_key, [*older_facts,
                                         *session.get('conversation_customer_statements', [])[-4:]]),
                                     'selected_offering_id':previous.get('selected_offering_id'),
                                     'offering_ids':previous.get('offering_ids',[])}, agent_state=agent_state)
        if text and agent_state.get('_validated_grounded') is True:
            from service.agent_knowledge import displayed_catalogue_ids
            references = displayed_catalogue_ids(text,knowledge)
            if references:
                agent_state.update(offering_ids=references,last_offering_ids=references)
                agent_state['sources'] = list(dict.fromkeys([*agent_state.get('sources',[]),*references]))
                emit('catalogue_choices_linked',outcome='exact_public_price_matches',count=len(references))
        if (channel == 'email' and agent_state.get('_validated_grounded') is True
                and agent_state.get('_response_kind') == 'answer'):
            sources = agent_state.get('sources') or []
            from service.grounded_statements import public_catalogue_email, published_email_facts
            agent_state['_published_email_facts'] = published_email_facts(sources, knowledge, question)
            agent_state['_public_catalogue_email'] = public_catalogue_email(text, sources, knowledge, question)
            if len(sources) == 1 and sources[0].startswith(('faq:', 'matched_faq:')):
                row = knowledge.get(sources[0]) or {}
                if row.get('answer_complete', True):
                    agent_state['_email_faq_question'] = row.get('question')
        requested_action = agent_state.get('requested_action')
        if isinstance(requested_action, str) and requested_action in allowed_actions and self.module_storage is not None:
            from service.agent_modules import allowed
            if not allowed(self.module_storage, self.tenant_key, requested_action):
                allowed_actions.remove(requested_action)
        if (agent_state.get('_validated_grounded') is True and requested_action in allowed_actions):
            # Render an existing authenticated request form. This is only a
            # customer-controlled next step, never an executed model action.
            selected.insert(0, {'type': requested_action, 'label': {
                'consultation': 'Book consultation', 'quote': 'Request quote',
                'callback': 'Request callback',
            }[requested_action]})
        else:
            agent_state.pop('requested_action', None)
        if text:
            text, selected = enforce_platform_reply(
                self.tenant_key, question, text, selected, history, destinations,
            )
        return {'reply': text, 'actions': selected[:3], 'agent':agent_state} if text else None

    @staticmethod
    def _optional_source(phase, read, default):
        """A failing supplemental source cannot discard independent verified facts."""
        try:
            value = read()
            if isinstance(default, list) and isinstance(value, (list, tuple)):
                return list(value)
            if default is not None and not isinstance(value, type(default)):
                raise TypeError('invalid_optional_source')
            return value
        except Exception as exc:
            from service.chat_diagnostics import emit
            emit('chat_optional_failure', phase=phase, error_type=type(exc).__name__)
            return default

    def _optional_faq_rows(self, question=None):
        from service.faq_integrity import safe_public_faqs
        rows = self._optional_source('faq_retrieval',
            lambda: self.faq.best_match(question, top_k=5) if question is not None else self.faq.all(), [])
        return rows if question is not None else safe_public_faqs(rows)

    def _answer_from_website(self, question: str) -> Optional[str]:
        if not self.website_knowledge or not self.rewriter:
            return None
        answer = getattr(self.rewriter, "answer_from_website", None)
        if not callable(answer):
            return None
        from service.website_knowledge import relevant_passages

        passages = relevant_passages(self.website_knowledge, question)
        return answer(question, passages) if passages else None

    def _conversion_action(self, user_text: str, channel: str) -> Optional[Tuple[str, str]]:
        if channel != "web" or not isinstance(self.sales_actions, dict):
            return None
        modules = None
        if self.module_storage is not None:
            from service.agent_modules import decisions
            modules = decisions(self.module_storage, self.tenant_key, ('consultation', 'quote', 'callback'))
        text = self._action_request_text(user_text)
        if (re.search(r"\b(cancel|cancellation|reschedule|change|move|refund|existing|already booked|"
                      r"cancelar|cancelación|reprogramar|cambiar|anular|annuler|annulation|reporter|modifier|"
                      r"إلغاء|الغاء|تغيير|إعادة جدولة)\b", text)
                or re.search(r"\bmy (consultation|appointment|demo|meeting|quote|callback)\b", text)):
            return None
        if re.search(r"\b(what|which|when|where|how much|price|cost|tell me about)\b", text):
            return None
        if re.search(r"\b(?:can|could|does|do|will|would)\s+(?:it|v7|this|the\s+(?:chat|widget|bot|assistant))\b", text):
            return None
        intent = re.search(
            r"\b(book|schedule|arrange|request|need|want|get|set up|sign up for|"
            r"reservar|agendar|organizar|pedir|solicitar|quiero|necesito|gustaría|"
            r"réserver|planifier|organiser|demander|souhaite|veux|voudrais|besoin|"
            r"احجز|أحجز|حجز|أريد|اريد|أحتاج|احتاج|اطلب|طلب)\b", text)
        requests = (
            ("consultation", r"\b(consultation|appointment|demo|meeting|cita|consulta|demostración|reunión|rendez-vous|démo|démonstration|réunion|موعد|استشارة|عرض توضيحي|اجتماع)\b"),
            ("quote", r"\b(quote|quotation|estimate|bulk order|custom pricing|presupuesto|cotización|devis|estimation|عرض سعر|تقدير تكلفة)\b"),
            ("callback", r"\b(call me|call back|callback|speak to (someone|a person|sales|the team)|talk to a human|llámame|llamen|devolver la llamada|rappelez-moi|rappelle-moi|appelez-moi|rappel|اتصل بي|اتصلوا بي|عاود الاتصال)\b"),
        )
        for action_type, pattern in requests:
            settings = self.sales_actions.get(action_type)
            if (not isinstance(settings, dict) or settings.get("enabled") is not True
                    or (modules is not None and not modules[action_type]['allowed'])
                    or not re.search(pattern, text) or (action_type != "callback" and not intent)):
                continue
            if action_type == "consultation":
                return action_type, (
                    "Use the form below to choose an available consultation time, or send a request for the team to review. "
                    "A booking is confirmed only after the form succeeds. "
                    "Any price or assessment discussed is an estimate, not a final quote."
                )
            if action_type == "quote":
                return action_type, "Use the form below to describe what you need and request a quote from the team."
            return action_type, "Use the form below to request a callback from the team."
        return None

    def _business_label(self) -> str:
        return self.business_name or "this business"

    def _assistant_label(self) -> str:
        if self.business_name:
            return f"{self.business_name} sales assistant"
        return "sales assistant for this business"

    def _business_scope(self) -> str:
        fallback = {
            "product": "products, pricing, delivery, and branch details",
            "service": "services, availability, and business details",
        }.get(self.offering_singular, "offerings, availability, and business details")
        return conversation_scope(self.sales_context, fallback)

    def _opening_question(self) -> str:
        goal = str(self.sales_playbook.get("primary_goal") or "drive_sales")
        if goal == "book_consultation":
            return "What would you like to discuss with the team?"
        if goal == 'book_appointment':
            return 'Which service would you like an appointment for?'
        if goal == 'request_quote':
            return 'What do you need a quote for?'
        if goal == 'start_subscription':
            return 'What would you like your subscription to include?'
        if goal == "capture_leads":
            return "What can the team help you with today?"
        if goal == "answer_questions":
            return "What would you like to know?"
        return discovery_question(self.sales_context, self.offering_singular, self.offering_plural)

    def _greeting_reply(self) -> str:
        # Saved focus is planning context, and may be an instruction rather than
        # a customer-facing sentence. Introduce the assistant without reciting it.
        return f"Hi, I'm the {self._assistant_label()}. {self._opening_question()}"

    def _discovery_reply(self) -> str:
        value = self._primary_value_proposition()
        if not value and self._business_scope() in self._opening_question():
            return self._opening_question()
        lead = f"I can help you explore {self._business_scope()}."
        if value:
            lead = f"{lead} {value}"
        return f"{lead} {self._opening_question()}"

    def _primary_value_proposition(self) -> str:
        propositions = self.sales_context.get("value_propositions") or []
        if not isinstance(propositions, list) or not propositions:
            return ""
        return str(propositions[0] or "").strip()

    def _handoff_reply(self) -> str:
        configured = str(self.sales_playbook.get("handoff_message") or "").strip()
        if configured:
            # A business may use an external contact form or email handoff.
            # Do not force every tenant to collect contact details in chat.
            return configured
        return "Please send a phone number or email, plus a short note about what you need, so the team can follow up."

    def _tone_settings(self) -> Tuple[str, int]:
        style = "friendly"
        max_sentences = 2
        if self.overrides:
            try:
                candidate = str(self.overrides.get("tone.style") or style).strip().lower()
                if candidate in {"friendly", "professional", "concise"}:
                    style = candidate
                max_sentences = int(self.overrides.get("tone.max_sentences") or max_sentences)
            except (TypeError, ValueError):
                max_sentences = 2
        return style, min(max(max_sentences, 1), 4)

    def _simple_plan(self, intent: str, action: str, session: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "intent": intent,
            "action": action,
            "category": None,
            "product_name": None,
            "postcode": session.get("postcode"),
            "sku": session.get("last_sku"),
            "handoff_channel": None,
            "needs_clarification": False,
            "clarification_question": "",
            "meta": {"max_items": 0},
        }

    # ------------------------------------------------------------------
    # Detection helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _unrelated_task(text: str) -> bool:
        """High-confidence task requests, not mentions of technical services."""
        from service.conversation_turns import unrelated_task
        return unrelated_task(text)

    def finalize_navigation(self, response, channel):
        from service.platform_offer_knowledge import current_promotion_reply
        response['reply'] = current_promotion_reply(self.tenant_key, response['reply'])
        if channel not in {'web', 'test', 'whatsapp'}:
            return response
        from service.website_destinations import buttonize_reply
        from service.channel_intelligence import navigation_targets
        if channel == 'whatsapp':
            from service.channel_intelligence import append_message_links
            agent = response.get('agent')
            if response.get('intent') == 'conversation' and isinstance(agent, dict):
                # Acknowledgements are not requests to repeat the last destination.
                agent['navigation_ids'] = []
            selected = agent.get('navigation_ids') if isinstance(agent, dict) else []
            selected = list(selected) if isinstance(selected, list) else []
            action_urls = {action['url'] for action in (response.get('actions') or [])
                           if isinstance(action, dict) and action.get('type') == 'navigate'
                           and isinstance(action.get('url'), str) and action['url'].strip()}
            if not selected and not action_urls and not re.search(r'https?://', response['reply'], re.I):
                return response
            targets = navigation_targets(self, self.tenant_key)
            body, inline = buttonize_reply(response['reply'], targets)
            # Resolve both model IDs and deterministic controls against this workspace.
            # Never repeat a raw, unverified URL from a knowledge document.
            if re.search(r'https?://', body, re.I):
                body = 'Please ask the team to confirm the correct page.'
            urls = [row['url'] for row in inline if row.get('type') == 'navigate']
            urls.extend(sorted(action_urls))
            by_url = {row['url']: row['id'] for row in targets}
            selected = [by_url[url] for url in urls if url in by_url] + selected
            approved = {row['id'] for row in targets if row.get('enabled', True)}
            chosen = next((key for key in selected if isinstance(key, str) and key in approved), None)
            if chosen:
                body = re.sub(r'(?i)\b(?:click|tap|use) (?:the )?button(?: below)?\b', 'Use the link', body)
                linked = append_message_links(body, targets, [chosen])
                if linked == body:
                    linked = append_message_links('Ask the team for details here.', targets, [chosen])
                body = linked
            response['reply'] = body
            return response
        if 'http' not in response['reply'] and not response.get('actions'):
            return response
        text, actions = buttonize_reply(response['reply'], navigation_targets(self, self.tenant_key), response.get('actions'))
        response['reply'] = text
        if actions:
            response['actions'] = actions
        return response

    def _specific_service_question(self, question):
        text = self._normalize_text(question)
        match = re.match(r'^(?:do|can|could|would) you (?:also )?'
                         r'(service|repair|install|maintain|offer|provide|do) (.+)', text)
        if not match:
            return False
        verb, subject = match.groups()
        if verb in {'offer', 'provide', 'do'} and not re.search(
                r'\b(?:services?|repairs?|installation|maintenance|servicing|appointments?|cleaning|fitting)\b', subject):
            return False
        if subject in {'services', 'any services', 'appointments', 'repairs'}:
            return False
        item = self._exact_catalog_item_in_text(question)
        return not item or bool(re.search(r'\b(?:and|or)\b', subject))

    def _fallback_navigation_information(self, question, *, request_id):
        """A failed model must not turn booking/social questions into shopping.

        Reuse independently matched public FAQs/profile links for each requested
        part. Approved URLs become buttons in the normal finalization step.
        """
        if re.search(r'\b(?:cancel\w*|refunds?|complain\w*|deposits?|payments?|reschedul\w*)\b', question, re.I):
            return None
        parts = []
        if re.search(r'\b(?:book(?:ing)?|appointments?)\b', question, re.I):
            faq = self._find_faq('How do I book an appointment?', {}, request_id=request_id)
            if faq and re.search(r'\b(?:book(?:ing)?|appointments?)\b', faq['question'], re.I):
                parts.append(faq['answer'])
        if re.search(r'\b(?:socials?|instagram|tiktok|facebook|linkedin|youtube)\b', question, re.I):
            social = self._store_info_answer('social media')
            if not social:
                faq = self._find_faq('Where can I follow you on social media?', {}, request_id=request_id)
                if faq and re.search(r'\b(?:social|instagram|tiktok|facebook|linkedin|youtube)\b', faq['question'], re.I):
                    social = faq['answer']
            if social:
                parts.append(social)
        return '\n\n'.join(parts) if parts else None

    def _looks_out_of_scope(self, text: str) -> bool:
        t = self._clean_text(text)
        if not t:
            return False
        hints = [hint for hint in self._OUT_OF_SCOPE_HINTS
                 if re.search(r"\b" + re.escape(hint) + r"\b", t)]
        if not hints or self._looks_like_product_query(text):
            return False
        descriptions = [str(self.sales_context.get(key) or "")
                        for key in ("name", "about", "business_focus", "categories")]
        pages = self.website_knowledge.get("pages", [])
        if isinstance(pages, list):
            descriptions.extend(str(page.get("title") or "") + " " + str(page.get("text") or "")
                                for page in pages if isinstance(page, dict))
        tenant_scope = self._clean_text(" ".join(descriptions))
        return any(not re.search(r"\b" + re.escape(hint) + r"\b", tenant_scope)
                   for hint in hints)

    def _looks_like_branch_or_delivery_question(self, text: str) -> bool:
        t = self._clean_text(text)
        if not t:
            return False

        for p in self._BRANCH_PHRASES:
            if p in t:
                return True
        for p in self._DELIVERY_PHRASES:
            if p in t:
                return True

        if "nearest" in t and ("branch" in t or "store" in t):
            return True
        if "closest" in t and ("branch" in t or "store" in t):
            return True
        if "deliver" in t or "delivery" in t:
            return True

        return False

    def _is_greeting(self, text: str) -> bool:
        t = self._clean_text(text)
        if not t:
            return False
        if t in self._GREETINGS:
            return True
        # A greeting followed by a business topic ('hi prices', 'hello refund')
        # is a real question. Only harmless greeting suffixes stay local.
        if any(t == greeting + ' ' + suffix for greeting in self._GREETINGS
               for suffix in ('there', 'again', 'everyone', 'team', 'folks', 'bot')):
            return True
        return bool(difflib.get_close_matches(t, list(self._GREETINGS), n=1, cutoff=0.88))

    def _is_smalltalk(self, text: str) -> bool:
        t = self._clean_text(text)
        if not t:
            return False
        return t in self._SMALLTALK

    def _looks_like_product_query(self, user_text: str, *, catalog=None) -> bool:
        catalog = self.catalog if catalog is None else catalog
        t = self._normalize_text(user_text)
        if not t:
            return False

        if self._is_smalltalk(t):
            return False

        # Search accepts partial tokens (e.g. "are" in "care"). It is a
        # retrieval tool, not an intent classifier for arbitrary questions.
        if re.match(r'^(?:who|where|when)\b', t):
            return False
        if re.search(
            r'\b(?:stay\s+within|keep\s+(?:my\s+|ai\s+)?(?:spend|spending|budget|costs?)\s+(?:under|within|below)|'
            r'cap\s+(?:my\s+)?(?:ai\s+)?(?:spend|spending|budget)|'
            r'(?:ai\s+)?(?:prepaid\s+)?credit\s+(?:runs?\s+out|leftover|unused)|'
            r'for\s+(?:around|about)\s+\d+\s+(?:enquir\w*|messages?|chats?|conversations?))\b',
            t,
        ):
            return False
        if self._PRICE_REQUEST.search(t) or re.search(r'\b(?:most expensive|priciest|dearest)\b', t):
            return True
        if any(re.search(r'(?<!\w)' + re.escape(w) + r'(?!\w)', t) for w in self._BUY_WORDS):
            return True
        from retrieval.faq_store import _meaningful_tokens
        query = ' '.join(_meaningful_tokens(t))
        if catalog:
            try:
                if query and catalog.search(text=query, limit=1):
                    return True
            except Exception:
                logger.debug("V7 catalog probe failed", exc_info=True)

        if re.search(r"[$£€]", user_text) or re.search(r"\b(under|below|less than)\b", t):
            return True

        toks = t.split()
        if len(toks) == 1:
            tok = toks[0]
            if tok in {"ai", "bot"}:
                return False

        return False

    def _is_explicit_shopping_request(self, user_text: str) -> bool:
        text = self._clean_text(user_text)
        return any(word in text for word in self._EXPLICIT_SHOPPING_WORDS)

    def _requests_handoff(self, user_text: str) -> bool:
        text = self._clean_text(self._action_request_text(user_text))
        if any(phrase in text for phrase in self._HANDOFF_PHRASES):
            return True
        subscriptions = self.sales_playbook.get('primary_goal') == 'start_subscription'
        if self.business_core and not subscriptions:
            subscriptions = any(row.get('type') == 'subscription'
                                for row in self.business_core.public_context()['offerings'])
        return bool(subscriptions and re.search(
            r'\b(?:start|join|begin|discuss|sign up for|subscribe to)\s+(?:a |the |your )?(?:subscription|membership|plan)\b',
            text,
        ))

    @staticmethod
    def _action_request_text(user_text: str) -> str:
        from service.customer_intent import affirmative_request_text
        return affirmative_request_text(user_text)

    @classmethod
    def _explicit_human_request(cls, user_text: str) -> bool:
        clauses = cls._action_request_text(user_text)
        # These ask about the need or meaning of a handoff, rather than asking
        # us to collect contact details. Other business questions go to AI too.
        if re.match(r"^(?:do i need|what is|how does|tengo que|qué es|qu['’]est-ce|هل يجب)\b", clauses):
            return False
        return bool(re.search(
            r'\b(?:talk|speak|chat)\s+(?:to|with)\s+(?:a |the |your )?(?:human|person|someone|team|staff)|'
            r"\b(?:i\s+(?:need|want)|i['’]d\s+like|get me)\s+(?:a\s+)?(?:human|real person|person)\b(?!\s+resources?\b)|"
            r'\b(?:call me back|contact me|human agent|real person)\b|'
            r'\b(?:can|could|will) (?:someone|somebody|anyone|you)(?: please)? (?:call|ring|phone) me\b|'
            r'\b(?:hablar|chatear|comunicarme)\s+con\s+(?:(?:una?|el|tu)\s+)?(?:persona|alguien|equipo|humano|agente)\b|'
            r'\b(?:parler|discuter)\s+(?:avec|à)\s+(?:(?:un|une|le|la|votre)\s+)?(?:personne|humain|équipe|conseiller)\b|'
            r'(?:التحدث مع|التكلم مع|أكلم|اكلم)\s+(?:شخص|إنسان|انسان|موظف|الفريق|أحد)', clauses,
        ))

    def _store_info_answer(self, user_text: str) -> Optional[str]:
        text = self._clean_text(user_text)
        if not text:
            return None
        detail = self._single_contact_detail(user_text)
        if detail:
            return detail

        certifications = self.business_profile.get("certifications") or []
        if (not re.search(r"\b(buy|purchase|price|prices|products?|items?|catalogue|catalog|sell)\b", text)
                and re.search(r"\b(certifications?|certified|accredited|accreditations?|inspected)\b", text)):
            listed = [item.strip() for item in certifications if isinstance(item, str) and item.strip()]
            if listed:
                return "The business lists these certifications: " + ", ".join(listed) + "."
        social = self.business_profile.get("social") or {}
        if isinstance(social, dict):
            requested = [key for key in social if key.lower() in text or "social media" in text
                         or re.search(r'\bsocials?\b', text)]
            links = [f"{key}: {social[key]}" for key in requested if isinstance(social[key], str) and social[key].strip()]
            if links:
                return "You can follow us here:\n\n" + "\n".join(links)

        return self.directory_answer(text, include_description=True)

    def _single_contact_detail(self, question):
        from service.faq_integrity import question_key
        key = question_key(question).replace("’", "'")
        match = re.fullmatch(r"(?:(?:what is|what's|can i have) your |your )?"
                             r"(phone number|telephone number|email address)", key)
        wanted = plain_requests.contact_detail_wanted(question)
        if match:
            wanted = 'email' if match[1] == 'email address' else 'phone'
        if not wanted:
            return None
        if wanted == 'email':
            email = self.business_profile.get('email')
            if isinstance(email, str) and re.fullmatch(r"[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+", email.strip()):
                return f"Our email address is {email.strip()}."
        else:
            phone = self.business_profile.get('phone')
            if isinstance(phone, str) and re.fullmatch(r"\+?[\d ()-]{5,30}", phone.strip()):
                return f"Our phone number is {phone.strip()}."
        return None

    def directory_answer(self, user_text: str, *, include_description: bool = False) -> Optional[str]:
        """Answer from the public branch and contact directory."""
        text = self._clean_text(user_text)
        if self.geo and plain_requests.asks_location(user_text):
            branches = self.geo.branches()
            places = []
            for branch in branches[:3]:
                address = ', '.join(str(branch.get(key)).strip() for key in ('address', 'postcode') if branch.get(key))
                if address:
                    places.append(f"{branch.get('name') or 'Our address'}: {address}")
            if places:
                if len(branches) > 3:
                    places.append("Share your postcode and I'll find the nearest one.")
                return "You can find us here:\n" + "\n".join(places)
        if self.geo and re.search(r"\b(opening hours|open hours|business hours|what time.*(?:open|close))\b", text):
            branches = self.geo.branches()
            named = [branch for branch in branches if str(branch.get("name") or "").strip()
                     and str(branch["name"]).casefold() in text.casefold()]
            selected = named or branches
            details = []
            for branch in selected[:3]:
                hours = branch.get("hours") or {}
                if isinstance(hours, dict) and hours:
                    schedule = "; ".join(f"{day}: {value}" for day, value in hours.items() if value)
                    if schedule:
                        details.append(f"{branch.get('name') or branch.get('id')}: {schedule}")
            if details:
                if not named and len(branches) > 3:
                    details.append("For another branch, tell me its name.")
                return "Opening hours:\n" + "\n".join(details)

        is_contact_question = (
            any(phrase in text for phrase in self._STORE_INFO_PHRASES)
            or bool(re.fullmatch(r'(?:contact|phone|telephone|email|website)(?: details| address| number)?', text))
            or bool(re.search(r'\b(?:contact|phone|telephone|email)\s+(?:you|the team|your team|someone)\b', text))
        )
        is_about_question = include_description and "about" in text and any(word in text for word in ("business", "company", "store"))
        if not is_contact_question and not is_about_question:
            return None

        name = str(self.business_profile.get("name") or self.business_name or "the business").strip()
        phone = str(self.business_profile.get("phone") or "").strip()
        email = str(self.business_profile.get("email") or "").strip()
        website = str(self.business_profile.get("website") or "").strip()
        about = str(self.business_profile.get("about") or "").strip()

        if is_about_question and about:
            return about

        if "website" in text and website:
            return f"{name}'s website is {website}."

        contact_options: List[str] = []
        if phone:
            contact_options.append(f"phone at {phone}")
        if email:
            contact_options.append(f"email at {email}")
        if contact_options:
            if len(contact_options) == 1:
                answer = f"You can contact {name} by {contact_options[0]}."
            else:
                answer = f"You can contact {name} by {contact_options[0]} or {contact_options[1]}."
            if website and "website" not in text:
                answer = f"{answer} You can also visit {website}."
            return answer

        return "Contact details are not configured for this business yet."

    def _delivery_information_answer(self, user_text: str) -> Optional[str]:
        """Answer configured general policy questions before requesting a postcode."""
        if not self.policy:
            return None
        text = self._clean_text(user_text)
        collection = any(term in text for term in (
            "click and collect", "click & collect", "can i collect", "can we collect",
            "do you offer collection", "pick up", "pickup",
        ))
        policy_question = any(term in text for term in (
            "delivery notes", "delivery policy", "delivery rules", "shipping policy",
            "free delivery", "delivery exceptions", "service exceptions", "holiday delivery",
        ))
        date_match = re.search(r"\b\d{4}-\d{2}-\d{2}\b", user_text)
        dated_delivery = bool(date_match and ("deliver" in text or collection))
        if not collection and (self._extract_postcode(user_text) or not (policy_question or dated_delivery)):
            return None
        parts = []
        if collection:
            parts.append("Click and collect is available." if self.policy.click_and_collect()
                         else "Click and collect is not currently available.")
        notes = self.policy.delivery_notes()
        if notes and not collection:
            parts.append("Delivery notes: " + notes)
        notices = self.policy.service_notices(date_match.group(0) if date_match else None)
        parts.extend("Service notice — " + note for note in notices)
        if not parts:
            return None
        if not collection:
            parts.append("Share your postcode to check the standard delivery fee and minimum order for your area.")
        return "\n".join(parts)

    def _current_offers(self, user_text: str) -> Optional[Dict[str, Any]]:
        """Return only current tenant offers, optionally scoped to a named product."""
        if (re.search(r"\b(?:do|can|could)\s+you\s+offer\b", user_text, re.I)
                and not re.search(
                    r"\b(?:offers|deals?|discounts?|promotions?|sales?|specials?|bogo|coupons?)\b",
                    user_text, re.I)):
            # Service/product availability belongs to tenant facts or catalog,
            # even when no exact FAQ exists. Only explicit promotions use offers.
            return None
        if not self._OFFER_REQUEST.search(user_text or ""):
            return None

        active: List[Dict[str, Any]] = []
        if self.offers:
            try:
                active = [offer for offer in self.offers.active() if isinstance(offer, dict)]
            except Exception:
                logger.exception("V7 offer lookup failed")

        product = self._offer_product_in_text(user_text)
        signup_requested = bool(self._SIGNUP_OFFER_REQUEST.search(user_text))
        kind = {'offer_kind': 'signup_discount'} if signup_requested else {}
        if signup_requested:
            active = [offer for offer in active if offer.get('deal_type') == 'signup_discount' or (
                offer.get('deal_type', 'custom') == 'custom' and self._SIGNUP_OFFER_REQUEST.search(
                    str(offer.get('title', '')) + ' ' + str(offer.get('description', ''))))]
        if product:
            sku = str(product.get("sku") or "").strip()
            active = [
                offer
                for offer in active
                if not offer.get("product_skus") or sku in offer.get("product_skus", [])
            ]
            return {
                **kind,
                "items": active,
                "matched_product_name": str(product.get("name") or "").strip(),
                "matched_product_sku": sku,
            }
        return {"items": active, **kind}

    def _offer_product_in_text(self, user_text: str) -> Optional[Dict[str, Any]]:
        if not self.catalog:
            return None
        text = self._normalize_text(user_text)
        if not text:
            return None
        try:
            candidates = self.catalog.list_all_items()
        except Exception:
            return None

        matches: List[Tuple[int, Dict[str, Any]]] = []
        for item in candidates:
            if not isinstance(item, dict):
                continue
            name = self._normalize_text(str(item.get("name") or ""))
            if name and name in text:
                matches.append((len(name), item))
        return max(matches, key=lambda pair: pair[0])[1] if matches else None

    def _exact_catalog_item_in_text(self, user_text: str, *, catalog=None) -> Optional[Dict[str, Any]]:
        """Match an explicitly named catalog product or SKU without fuzzy guessing."""
        catalog = self.catalog if catalog is None else catalog
        if not catalog:
            return None

        text = self._normalize_text(user_text)
        if not text:
            return None

        try:
            candidates = catalog.list_all_items()
        except Exception:
            return None

        matches: List[Tuple[int, Dict[str, Any]]] = []
        for item in candidates:
            if not isinstance(item, dict):
                continue
            name = self._normalize_text(str(item.get("name") or ""))
            sku = self._normalize_text(str(item.get("sku") or ""))
            for identifier in (name, sku):
                if not identifier or len(identifier) < 3:
                    continue
                if re.search(rf"(?<!\w){re.escape(identifier)}(?!\w)", text):
                    matches.append((len(identifier), item))
                    break

        return max(matches, key=lambda pair: pair[0])[1] if matches else None

    def _price_product_in_text(self, user_text: str) -> Optional[Dict[str, Any]]:
        if self._PRICE_REQUEST.search(user_text or ""):
            exact = self._exact_catalog_item_in_text(user_text)
            if exact:
                return exact
        return self._only_item_described(user_text)

    def _only_item_described(self, user_text: str) -> Optional[Dict[str, Any]]:
        """The single product whose name contains every word the customer used to describe it."""
        if not self.catalog or not self._NAMED_ITEM_REQUEST.search(user_text or ""):
            return None
        from retrieval.faq_store import _QUESTION_WORDS
        ignored = _QUESTION_WORDS | self._SEARCH_STOP_WORDS | self._PRICE_WORDS
        words = [word for word in plain_requests._plain(user_text).split() if word not in ignored]
        amounts = [word for word in words if re.fullmatch(r"\d+(?:kg|g|l|ml|x)?", word)]
        for wanted in (words, [word for word in words if word not in amounts]):
            if not wanted or all(word.isdigit() for word in wanted):
                continue
            found = [item for item in self.catalog.list_all_items()
                     if isinstance(item, dict) and item.get('active') is not False and item.get('public') is not False
                     and set(wanted) <= set(plain_requests._plain(str(item.get('name') or '')).split())]
            if len(found) == 1:
                return found[0]
        return None

    def _catalogue_price_reply(self, item, session, *, request_id, t0):
        sku = str(item.get('sku') or '').strip()
        plan = self._simple_plan('price_check', 'PRICE_CHECK', session)
        plan['sku'] = sku
        facts = {'price': {key: item.get(key) for key in ('sku', 'name', 'price', 'unit', 'in_stock')},
                 'currency': self._catalog_currency()}
        text = self.renderer.render(user_text='', plan=plan, facts=facts, session=session)
        return self._wrap_reply(request_id=request_id, t0=t0, reply=text, intent='price_check',
            plan=plan, facts=facts, entities={'sku': sku, 'product_name': item.get('name')}, items=[])

    def _selected_generic_offering_ids(self, user_text: str, session: Dict[str, Any]) -> List[str]:
        """Interpret a choice only against the session's prior public results."""
        if session.get('last_items_source') != 'business_core':
            return []
        agent = session.get('sales_agent') if isinstance(session.get('sales_agent'), dict) else {}
        if agent.get('next_action') not in self._SELECTION_ACTIONS:
            return []
        previous = session.get('last_items')
        if not isinstance(previous, list):
            return []
        identifiers = [identifier for identifier in previous[:12] if isinstance(identifier, str)]
        number = self._SELECTION_NUMBER.match(user_text or '')
        if number and int(number.group(1)) <= len(identifiers):
            return [identifiers[int(number.group(1)) - 1]]
        if len(identifiers) == 1 and re.fullmatch(
            r"\s*(?:how much(?: is (?:it|that|this))?|what(?:'s| is) (?:its|the) price)\s*[?.!]*\s*",
            user_text or '', re.I,
        ):
            return identifiers
        return []

    def _selected_product_from_session(self, user_text: str, session: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Resolve a click or numbered choice only within the current session's last results."""
        if not self.catalog:
            return None
        agent = session.get("sales_agent") if isinstance(session.get("sales_agent"), dict) else {}
        number = self._SELECTION_NUMBER.match(user_text or '')
        position = plain_requests.ordinal(user_text)
        if number:
            position = int(number.group(1)) - 1
        references = agent.get('last_offering_ids')
        if position is not None and isinstance(references,list) and references:
            index = position
            if not 0<=index<len(references):
                return None
            key = references[index]
            # Keep mixed-list ordinals intact; never collapse native offerings
            # into product positions or fall back to an older catalogue list.
            if not isinstance(key,str) or not key.startswith('product:'):
                return None
            item = self.catalog.get_item_by_sku(key[len('product:'):])
            return (item if isinstance(item,dict) and item.get('active') is not False
                    and item.get('public') is not False else None)
        if session.get('last_items_source') == 'business_core':
            return None
        if (agent.get("next_action") not in self._SELECTION_ACTIONS
                and not agent.get('qualification_pending')):
            return None

        last_items = session.get("last_items")
        if not isinstance(last_items, list) or not last_items:
            return None
        skus = [str(sku).strip() for sku in last_items[:12] if str(sku).strip()]
        if not skus:
            return None

        if len(skus) == 1 and re.fullmatch(
            r"\s*(?:how much(?: is (?:it|that|this))?|what(?:'s| is) (?:its|the) price)\s*[?.!]*\s*",
            user_text or "", re.I,
        ):
            return self.catalog.get_item_by_sku(skus[0])

        if position is not None:
            index = position
            if 0 <= index < len(skus):
                return self.catalog.get_item_by_sku(skus[index])
            return None

        selected_text = self._normalize_text(user_text)
        if not selected_text:
            return None
        for sku in skus:
            item = self.catalog.get_item_by_sku(sku)
            if not isinstance(item, dict):
                continue
            name = self._normalize_text(str(item.get("name") or ""))
            item_sku = self._normalize_text(str(item.get("sku") or ""))
            if selected_text in {name, item_sku}:
                return item
        return None

    def _unavailable_product_in_text(self, user_text: str) -> Optional[Dict[str, Any]]:
        item = self._exact_catalog_item_in_text(user_text)
        return item if item and item.get("in_stock") is False else None

    def _in_stock_alternatives(self, unavailable_item: Dict[str, Any], *, limit: int = 3) -> List[Dict[str, Any]]:
        """Return related, tenant-catalog alternatives only when they are in stock."""
        return _in_stock_alternatives_helper(self.catalog, unavailable_item, limit=limit)

    def _comparison_items(self, user_text: str, *, request_id: str) -> Optional[List[Dict[str, Any]]]:
        if not self._COMPARISON_REQUEST.search(user_text or ""):
            return None

        if not self.catalog:
            return []

        request_match = re.search(r"\b(?:compare|comparison|difference between)\b", user_text, re.I)
        candidates_text = user_text[request_match.end() :] if request_match else user_text
        product_queries = [
            re.sub(r"^(?:the|a|an)\s+", "", value.strip(" ?!.,"), flags=re.I)
            for value in self._COMPARISON_SEPARATOR.split(candidates_text)
            if value.strip(" ?!.,")
        ]
        if len(product_queries) < 2:
            return []

        items: List[Dict[str, Any]] = []
        seen_skus = set()
        for query in product_queries[:2]:
            matches = self._catalog_search_safe(request_id, query=query, tags=[], limit=3)
            if not matches:
                return []
            item = matches[0]
            sku = str(item.get("sku") or "")
            if not sku or sku in seen_skus:
                return []
            seen_skus.add(sku)
            items.append(item)

        return items

    @staticmethod
    def _has_pending_handoff(session: Dict[str, Any]) -> bool:
        if str(session.get("last_intent") or "").strip().lower() in {
            "human_handoff",
            "handoff_contact_captured",
        }:
            return True
        agent = session.get("sales_agent")
        return isinstance(agent, dict) and agent.get("stage") == "handoff"

    @classmethod
    def _handoff_contact(cls, user_text: str, session: Dict[str, Any]) -> Dict[str, str]:
        del session
        contact: Dict[str, str] = {}
        phone_match = cls._PHONE_CANDIDATE.search(user_text or "")
        if phone_match:
            phone = normalize_phone(phone_match.group(0))
            if phone:
                contact["phone"] = phone

        email_match = cls._EMAIL_CANDIDATE.search(user_text or "")
        if email_match:
            contact["email"] = email_match.group(0).lower()

        name_match = cls._HANDOFF_NAME_CANDIDATE.search(user_text or "")
        if name_match:
            contact["name"] = " ".join(name_match.group(1).split())
        return contact

    def _find_faq(
        self,
        user_text: str,
        session: Dict[str, Any],
        *,
        request_id: str,
    ) -> Optional[Dict[str, str]]:
        """Find and safely render a tenant FAQ before asking the model to infer it."""
        if not self.faq:
            return None

        try:
            matches = self.faq.best_match(
                user_text,
                hint_tags=self._token_tags(user_text),
                min_sim=0.6,
            )
        except Exception as exc:
            self._exc(request_id, "V7.faq_lookup_failed", err=str(exc))
            return None

        if not matches or not isinstance(matches[0], dict):
            return None

        entry = matches[0]
        placeholders: Dict[str, str] = {}
        if self.business_name:
            placeholders["business_name"] = self.business_name

        postcode = self._normalize_postcode(str(session.get("postcode") or ""))
        if postcode:
            placeholders["postcode"] = postcode
            if self.policy:
                try:
                    placeholders["delivery_summary"] = self.policy.delivery_summary(postcode) or ""
                except Exception as exc:
                    self._exc(request_id, "V7.faq_delivery_summary_failed", err=str(exc))

        answer = self._optional_source('faq_render', lambda: self.faq.render_answer(entry, placeholders), '').strip()
        if not answer:
            return None
        return {"question": str(entry.get("q") or ""), "answer": answer}

    def _last_named_product(self, session: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """The one product under discussion, or None when a list leaves it unclear."""
        shown = session.get('last_items')
        sku = None
        if session.get('last_intent') == 'price_check':
            sku = session.get('last_sku')
        elif isinstance(shown, list) and len(shown) == 1:
            sku = shown[0]
        item = self.catalog.get_item_by_sku(sku) if self.catalog and isinstance(sku, str) and sku else None
        return item if isinstance(item, dict) and item.get('active') is not False and item.get('public') is not False else None

    def _nearest_above_limit(self, plan: Dict[str, Any], *, request_id: str) -> Optional[Tuple[str, Dict[str, Any]]]:
        """Say plainly that nothing fits the budget, and name the cheapest real match."""
        meta = plan.get('meta') or {}
        name, limit = plan.get('product_name'), meta.get('max_price')
        if not isinstance(limit, (int, float)) or not name:
            return None
        found = self._catalog_search_safe(request_id, query=name, tags=meta.get('search_tags') or [], limit=50)
        found = self._topic_enforce(found, required=meta.get('required_terms') or [])
        priced = [row for row in self._post_filter_items(found, {'sort': 'price_asc'})
                  if isinstance(row.get('price'), (int, float)) and row.get('in_stock') is not False]
        if not priced:
            return None
        line = self.renderer._format_item_line(priced[0], self._catalog_currency())
        return f"I couldn't find {name} within that budget. The cheapest I found is {line}.", priced[0]

    # ------------------------------------------------------------------
    # Retry search
    # ------------------------------------------------------------------

    def _retry_search_if_worth_it(
        self,
        plan: Dict[str, Any],
        *,
        user_text: str,
        request_id: str,
    ) -> Optional[List[Dict[str, Any]]]:
        if not self.catalog:
            return None

        meta = plan.get("meta") or {}
        q = (plan.get("product_name") or user_text or "").strip()
        q_clean = self._normalize_text(q)

        tokens = [t for t in q_clean.split() if t]
        if not tokens or len(tokens) > 3:
            return None

        try:
            limit = int(meta.get("max_items") or 12)
        except Exception:
            limit = 12

        for token in reversed(tokens):
            if token in self._SEARCH_STOP_WORDS:
                continue
            items = self._catalog_search_safe(request_id, query=token, tags=[token], limit=limit)
            items = self._post_filter_items(items, meta)
            if items:
                self._info(request_id, "V7.catalog.retry", token_length=len(token), limit=limit)
                return items
        return None

    # ------------------------------------------------------------------
    # Wrappers / request helpers
    # ------------------------------------------------------------------

    def _planned_generic_offering(self, plan: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Resolve a model-selected name to active local facts, never inferred terms."""
        if not self.business_core or plan.get('needs_clarification'):
            return None
        if str(plan.get('action') or '').upper() not in {'SEARCH_PRODUCTS', 'PRICE_CHECK'}:
            return None
        name = plan.get('product_name')
        if not isinstance(name, str) or not name.strip() or len(name) > 240:
            return None
        # A current retail record retains its existing price and availability path.
        if self._exact_catalog_item_in_text(name):
            return None
        normalized_name = ' '.join(name.casefold().split())
        rows = self.business_core.document()['offerings']
        identifiers = [row['id'] for row in rows
                       if row['active'] and ' '.join(row['name'].casefold().split()) == normalized_name]
        if not identifiers:
            return None
        return self.business_core.answer_details(name, selected_ids=identifiers)

    def _wrap_generic_reply(
        self, generic: Dict[str, Any], *, request_id: str, t0: float,
        plan: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        offerings = generic['offerings']
        facts = {
            'items': offerings,
            'business_knowledge': {
                'source': 'business_core',
                'locations': generic['locations'],
                'business_rules': generic['business_rules'],
            },
        }
        entities = {'offering_ids': [item['id'] for item in offerings]}
        if len(offerings) == 1:
            entities['offering_id'] = offerings[0]['id']
        return self._wrap_reply(
            request_id=request_id, t0=t0, reply=generic['reply'],
            intent='business_knowledge', plan=plan, facts=facts,
            entities=entities, items=[],
        )

    def _wrap_reply(
        self,
        *,
        request_id: str,
        t0: float,
        reply: str,
        intent: Optional[str],
        plan: Optional[Dict[str, Any]],
        facts: Dict[str, Any],
        entities: Dict[str, Any],
        items: List[Dict[str, Any]],
        actions: Optional[List[Dict[str, str]]] = None,
        agent: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        dt_ms = int((time.perf_counter() - t0) * 1000)
        safe_facts = dict(facts or {})
        safe_facts.setdefault(
            "sales_context",
            {
                "categories": list(self.sales_context.get("categories") or []),
                "offering_type": self.sales_playbook["offering_type"],
            },
        )
        ui = {
            "has_catalog": bool(items),
            "catalog_items": self._format_items_for_ui(items or []),
        }
        result = {
            "reply": reply,
            "mode": "v7",
            "intent": intent or "unknown",
            "entities": entities or {},
            "facts": safe_facts,
            "ui": ui,
            "meta": {"request_id": request_id, "latency_ms": dt_ms},
        }
        if actions:
            result["actions"] = actions
        if agent:
            result['agent'] = agent
        return result

    def _catalog_categories(self) -> List[Dict[str, Any]]:
        if not self.catalog:
            return []
        try:
            categories = self.catalog.categories()
        except Exception:
            return []
        return [category for category in categories if isinstance(category, dict)]

    def _get_request_id(self, ctx: Any) -> Optional[str]:
        try:
            md = getattr(ctx, "metadata", None) or {}
            if isinstance(md, dict):
                return md.get("rid") or md.get("request_id")
        except Exception:
            return None
        return None

    # ------------------------------------------------------------------
    # Postcodes
    # ------------------------------------------------------------------

    def _normalize_postcode(self, text: str) -> Optional[str]:
        if not text:
            return None
        raw = text.strip().upper()

        m = self._POSTCODE_FULL.search(raw)
        if m:
            return f"{m.group(1)} {m.group(2)}"

        m2 = self._POSTCODE_OUTWARD.fullmatch(raw)
        if m2:
            return m2.group(1)

        return None

    def _extract_postcode(self, user_text: str) -> Optional[str]:
        if not user_text:
            return None

        s = user_text.strip().upper()

        m = self._POSTCODE_FULL.search(s)
        if m:
            return f"{m.group(1)} {m.group(2)}"

        compact = re.sub(r"[^A-Z0-9]", "", s)
        pc = self._normalize_postcode(compact)
        if pc:
            if len(user_text.split()) <= 4 or "POSTCODE" in s or "DELIVERY" in s or "NEAREST" in s or "BRANCH" in s:
                return pc

        return None

    # ------------------------------------------------------------------
    # Query building / plans
    # ------------------------------------------------------------------

    def _parse_modifiers(self, text: str) -> Dict[str, Any]:
        t = self._clean_text(text)

        sort = None
        if re.search(r"\b(cheapest|chepest|cheap|lowest|low)\b", t):
            sort = "price_asc"
        if re.search(r"\b(most expensive|highest|expensive|premium)\b", t):
            sort = "price_desc"

        max_price = None
        m = re.search(r"\b(under|below|less than)\s*£?\s*(\d+(\.\d+)?)\b", t)
        if m:
            try:
                max_price = float(m.group(2))
            except Exception:
                max_price = None
        elif (budget := plain_requests.budget(text)) is not None:
            max_price = budget

        return {"sort": sort, "max_price": max_price, "tags": []}

    def _required_terms_from_text(self, text: str) -> List[str]:
        t = self._normalize_text(text)
        if not t:
            return []
        return [
            token
            for token in t.split()
            if token not in self._SEARCH_STOP_WORDS and self._catalog_has_match(token)
        ]

    def _strip_modifier_words(self, text: str) -> str:
        s = self._normalize_text(text)
        s = re.sub(
            r"\b(cheapest|chepest|cheap|lowest|low|most|expensive|highest|premium|best|"
            r"under|below|less|than)\b",
            " ",
            s,
        )
        s = re.sub(r"[$£€]", " ", s)
        s = re.sub(r"\s+", " ", s).strip()
        return s

    def _heuristic_plan(self, user_text: str, request_id: str) -> Optional[Dict[str, Any]]:
        t = self._normalize_text(user_text)
        if not t:
            return None

        mods = self._parse_modifiers(t)
        # The budget and anything the customer ruled out are not search terms.
        t = plain_requests.without_unwanted(plain_requests.without_price_limit(t))
        if plain_requests.budget(user_text) is not None:
            t = ' '.join(word for word in plain_requests.without_budget(t).split() if word not in {'get', 'spend', 'budget'})
        ranked = bool(mods.get('sort') or mods.get('max_price') is not None)
        if ranked:
            t = ' '.join(word for word in t.split() if word not in self._RANKED_FILLER)
        required = self._required_terms_from_text(self._strip_modifier_words(t) if ranked else t)
        browse_all = bool(self._BROWSE_ALL_PAT.search(t))

        core = "" if browse_all else (self._strip_modifier_words(t) or ('' if ranked else t))
        core = self._normalize_text(core)
        # Fuzzy catalog matching must not score sentence filler such as "the"
        # against "leather" and outrank the explicitly requested service.
        from retrieval.faq_store import _QUESTION_WORDS
        core = ' '.join(token for token in core.split()
                        if token not in _QUESTION_WORDS | self._SEARCH_STOP_WORDS)

        tags = self._token_tags(core)
        for x in mods.get("tags") or []:
            if x not in tags:
                tags.append(x)

        meta = {
            "max_items": 12,
            "search_tags": tags,
            "sort": mods.get("sort"),
            "max_price": mods.get("max_price"),
            "required_terms": required,
            "browse_all": browse_all,
            "search_scope": "full_store" if browse_all else "top_picks",
            "item_level": False,
            "wants_chunking": browse_all,
        }

        return {
            "intent": "search_product",
            "action": "SEARCH_PRODUCTS",
            "category": None,
            "product_name": core or None,
            "postcode": None,
            "sku": None,
            "handoff_channel": None,
            "needs_clarification": False,
            "clarification_question": "",
            "meta": meta,
        }

    def _safe_plan(self, user_text: str, session: Dict[str, Any], request_id: str) -> Dict[str, Any]:
        try:
            # BrainV7 allowlists and bounds the public planning context before
            # including it in an external model request.
            hints: Dict[str, Any] = {
                "business": self.sales_context,
                "categories": self._catalog_categories(),
            }

            plan = self.brain.plan(
                user_text=user_text,
                session=session,
                history=[],
                hints=hints,
            )
            if not isinstance(plan, dict):
                return {"intent": "unknown", "action": "DO_NOTHING", "meta": {"max_items": 12}}
            return plan
        except Exception as e:
            self._exc(request_id, "V7.brain_plan_failed", err=str(e))
            return {"intent": "unknown", "action": "DO_NOTHING", "meta": {"max_items": 12}}

    def _normalize_plan(self, plan: Dict[str, Any], user_text: str) -> Dict[str, Any]:
        p = dict(plan or {})
        action = (p.get("action") or "").strip().upper()

        category = p.get("category")
        product_name = p.get("product_name")

        if p.get("postcode"):
            p["postcode"] = self._normalize_postcode(str(p["postcode"])) or p["postcode"]

        if (category or product_name) and action in {"", "DO_NOTHING"}:
            p["action"] = "SEARCH_PRODUCTS"
            if (p.get("intent") or "").strip().lower() in {"", "unknown"}:
                p["intent"] = "browse_category" if category and not product_name else "search_product"

        focused_question = self.renderer._safe_clarification_question(p.get('clarification_question'))
        if action == 'ASK_SLOT' and focused_question:
            p['needs_clarification'] = True
        if p.get("needs_clarification") and not focused_question and self._looks_like_product_query(user_text):
            p["needs_clarification"] = False
            p["clarification_question"] = ""

        meta = p.get("meta") or {}
        if not isinstance(meta, dict):
            meta = {}
        meta.setdefault("max_items", 12)
        meta.setdefault("required_terms", self._required_terms_from_text(user_text))
        p["meta"] = meta

        p.setdefault("category", None)
        p.setdefault("product_name", None)
        p.setdefault("postcode", None)
        p.setdefault("sku", None)
        p.setdefault("handoff_channel", None)
        p.setdefault("needs_clarification", False)
        p.setdefault("clarification_question", "")

        return p

    # ------------------------------------------------------------------
    # Execution
    # ------------------------------------------------------------------

    def _execute_plan(self, plan: Dict[str, Any], user_text: str, session: Dict[str, Any], request_id: str) -> Dict[str, Any]:
        facts: Dict[str, Any] = {}
        action = (plan.get("action") or "DO_NOTHING").strip().upper()
        intent = (plan.get("intent") or "unknown").strip().lower()
        meta = plan.get("meta") or {}

        category = plan.get("category")
        product_name = plan.get("product_name") or None

        raw_postcode = plan.get("postcode") or session.get("postcode")
        postcode = self._normalize_postcode(str(raw_postcode)) if raw_postcode else None

        if action == 'PRICE_CHECK' or intent == 'price_check':
            item = None
            sku = plan.get('sku')
            if self.catalog and isinstance(sku, str):
                item = self.catalog.get_item_by_sku(sku)
            if not item:
                item = self._exact_catalog_item_in_text(str(product_name or user_text))
            if isinstance(item, dict):
                facts['price'] = {key: item.get(key) for key in ('sku', 'name', 'price', 'unit', 'in_stock')}
                facts['currency'] = self._catalog_currency()
            return facts

        if action == 'FAQ_LOOKUP' or intent == 'faq':
            faq = self._find_faq(user_text, session, request_id=request_id)
            if faq:
                facts['faq'] = faq
            return facts

        if action == 'STORE_INFO' or intent == 'store_info':
            answer = self._store_info_answer(user_text) or self._delivery_information_answer(user_text)
            if answer:
                facts['store_info'] = {'answer': answer}
            return facts

        if action == "CHECK_DELIVERY" or intent == "check_delivery":
            if postcode:
                if self.policy:
                    date_match = re.search(r"\b\d{4}-\d{2}-\d{2}\b", user_text)
                    on_date = date_match.group(0) if date_match else None
                    try:
                        rule = self.policy.delivery_rule_for(postcode, on_date)
                        summary = self.policy.delivery_summary(postcode, on_date)
                    except Exception as e:
                        self._exc(request_id, "V7.delivery_failed", err=str(e))
                        rule, summary = None, ""
                    facts["delivery"] = {"postcode": postcode, "rule": rule, "summary": summary or "",
                                         "notes": self.policy.delivery_notes() or "",
                                         "notices": self.policy.service_notices(on_date, postcode)}
                else:
                    facts["delivery"] = {"postcode": postcode, "rule": None, "summary": ""}

                if self.geo:
                    try:
                        nb = self.geo.nearest_for_postcode(postcode)
                    except Exception as e:
                        self._exc(request_id, "V7.geo_failed", err=str(e))
                        nb = None
                    if nb:
                        facts.setdefault("branch", {})["nearest"] = nb

        if action == "SEARCH_PRODUCTS" or intent in {"search_product", "browse_category"}:
            query, tags = self._build_search_query(user_text, category, product_name, meta)
            try:
                limit = int((meta or {}).get("max_items") or 12)
            except Exception:
                limit = 12

            # Rank or cap prices across every match, not just the first few.
            ranked = bool(meta.get('sort') or isinstance(meta.get('max_price'), (int, float)))
            if self.catalog and (meta.get("browse_all") or (ranked and not product_name and not category)):
                try:
                    items = self.catalog.list_all_items()
                except Exception:
                    items = []
                if not ranked:
                    items = items[:limit]
            else:
                items = self._catalog_search_safe(request_id, query=query, tags=tags, limit=50 if ranked else limit)
            required = meta.get("required_terms") or self._required_terms_from_text(user_text)
            items = self._topic_enforce(items, required=required)
            items = self._post_filter_items(items, meta)[:limit]
            facts["items"] = items
            facts["currency"] = self._catalog_currency()
            facts["search_meta"] = {
                "scope": meta.get("search_scope") or "top_picks",
                "item_level": bool(meta.get("item_level")),
                "max_items": limit,
                "wants_chunking": bool(meta.get("wants_chunking")),
            }

        return facts

    def _catalog_search_safe(self, request_id: str, query: str, tags: List[str], limit: int) -> List[Dict[str, Any]]:
        if not self.catalog:
            return []
        if not query and not tags:
            return []
        try:
            items = self.catalog.search(text=query, tags=tags, limit=limit) or []
            if not isinstance(items, list):
                return []
            return [it for it in items if isinstance(it, dict)]
        except Exception as e:
            self._exc(request_id, "V7.catalog.search_failed", err=str(e))
            return []

    def _catalog_has_match(self, token: str) -> bool:
        if not self.catalog:
            return False
        try:
            return bool(self.catalog.search(text=token, limit=1))
        except Exception:
            return False

    def _catalog_currency(self) -> str:
        if not self.catalog:
            return "GBP"
        try:
            return str(self.catalog.currency() or "GBP").upper()
        except Exception:
            return "GBP"

    def _topic_enforce(self, items: List[Dict[str, Any]], required: List[str]) -> List[Dict[str, Any]]:
        required = [str(x).strip().lower() for x in (required or []) if str(x).strip()]
        if not required:
            return items

        kept: List[Dict[str, Any]] = []
        for it in items or []:
            name = str(it.get("name") or it.get("title") or "").lower()
            tags = it.get("tags") or []
            tags_s = " ".join([str(x).lower() for x in tags])
            if any(r in name or r in tags_s for r in required):
                kept.append(it)

        return kept if kept else items

    def _post_filter_items(self, items: List[Dict[str, Any]], meta: Dict[str, Any]) -> List[Dict[str, Any]]:
        return _post_filter_items_helper(items, meta)

    def _build_search_query(self, user_text: str, category: Optional[str], product_name: Optional[str], meta: Dict[str, Any]) -> Tuple[str, List[str]]:
        return _build_search_query_helper(user_text, category, product_name, meta, self._normalize_text)

    # ------------------------------------------------------------------
    # Entities / UI
    # ------------------------------------------------------------------

    def _entities_from_plan(self, plan: Dict[str, Any]) -> Dict[str, Any]:
        entities: Dict[str, Any] = {}
        if plan.get("category"):
            entities["category"] = plan["category"]
        if plan.get("postcode"):
            pc = self._normalize_postcode(str(plan["postcode"])) or plan["postcode"]
            entities["postcode"] = pc
        if plan.get("sku"):
            entities["sku"] = plan["sku"]
        if plan.get("product_name"):
            entities["product_name"] = plan["product_name"]
        if plan.get("handoff_channel"):
            entities["handoff_channel"] = plan["handoff_channel"]
        return entities

    def _format_items_for_ui(self, items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for it in items or []:
            if not isinstance(it, dict):
                continue
            out.append(
                {
                    "sku": it.get("sku") or it.get("id") or it.get("code"),
                    "name": it.get("name") or it.get("title"),
                    "price": it.get("price") or it.get("price_gbp") or it.get("amount"),
                    "unit": it.get("unit") or it.get("size") or "",
                    "in_stock": it.get("in_stock"),
                    "tags": it.get("tags") or [],
                    "category": it.get("category") or it.get("category_id"),
                    "url": it.get("url") or it.get("link"),
                    "image": it.get("image") or it.get("image_url"),
                    "raw": it,
                }
            )
        return out

    # ------------------------------------------------------------------
    # Text normalization
    # ------------------------------------------------------------------

    def _clean_text(self, text: str) -> str:
        t = (text or "").lower().strip()
        t = re.sub(r"[^a-z0-9\s$£€_-]+", " ", t)
        t = re.sub(r"\s+", " ", t).strip()
        return t

    def _normalize_text(self, text: str) -> str:
        t = self._clean_text(text)
        if not t:
            return t

        return t

    def _token_tags(self, text: str) -> List[str]:
        t = self._normalize_text(text)
        t = re.sub(r"[^a-z0-9\s_]+", " ", t)
        toks = [x.strip() for x in t.split() if x.strip()]
        out: List[str] = []
        for tok in toks:
            if tok not in out:
                out.append(tok)
        return out

    # ------------------------------------------------------------------
    # Logging
    # ------------------------------------------------------------------

    def _info(self, rid: str, msg: str, **fields: Any) -> None:
        try:
            if self.logger:
                self.logger.info("%s | %s | %s", rid, msg, self._compact(fields))
            else:
                logger.info("%s | %s | %s", rid, msg, self._compact(fields))
        except Exception:
            pass

    def _exc(self, rid: str, msg: str, **fields: Any) -> None:
        import sys
        from service.chat_diagnostics import emit
        error = sys.exc_info()[0]
        emit('handler_failed', phase=msg, error_type=error.__name__ if error else 'UnknownError')

    @staticmethod
    def _compact(d: Dict[str, Any]) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        for k, v in (d or {}).items():
            if v is None:
                continue
            if isinstance(v, str):
                out[k] = v if len(v) <= 400 else v[:400] + "…"
            elif isinstance(v, list):
                out[k] = v[:40]
            elif isinstance(v, dict):
                if len(v) > 25:
                    keys = list(v.keys())[:25]
                    out[k] = {kk: v.get(kk) for kk in keys}
                    out[k]["_truncated"] = True
                else:
                    out[k] = v
            else:
                out[k] = v
        return out

    @staticmethod
    def _clip(s: str, n: int) -> str:
        s = s or ""
        return s if len(s) <= n else s[:n] + "…"

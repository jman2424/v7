# service/message_handler.py
"""
MASTER MESSAGE HANDLER (V7-first, safe-dispatch)

Key upgrades in this remake:
- Keeps postcode + nearest-branch safe routing
- Does NOT pretend the system is broken for weak/noisy inputs
- Adds real session follow-up memory:
    * last_product_query
    * last_items
    * last_product_names
- Preserves existing category / sku / postcode memory
- Makes follow-up questions about previously listed items more likely to work downstream
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, replace
from contextlib import nullcontext
from typing import Any, Dict, List, Optional

from handlers.handler_v5 import MessageHandlerV5
from handlers.handler_v6 import MessageHandlerV6
from handlers.handler_v7 import MessageHandlerV7
from service.sales_agent import SalesAgentPolicy
from service.api_usage import usage_context
from service.validators import normalize_postcode
from . import DEFAULT_SESSION_TTL, HandlerDeps

logger = logging.getLogger("MessageHandler")

_KPI_EVENT_TYPES = {"msg_in", "msg_out", "error"}

_RE_HAS_ALPHA = re.compile(r"[A-Za-z]")
_RE_WORD3 = re.compile(r"[A-Za-z]{3,}")
_RE_MULTI_SPACE = re.compile(r"\s+")

_NEAREST_BRANCH_PAT = re.compile(
    r"\b(nearest|closest|nearby)\s+(branch|store|shop)\b"
    r"|\bmy\s+nearest\s+(branch|store|shop)\b"
    r"|\bnearst\s+(branch|store|shop)\b",
    re.I,
)

_POSTCODE_FULL_IN_TEXT = re.compile(r"\b([A-Z]{1,2}\d{1,2}[A-Z]?)\s*(\d[A-Z]{2})\b", re.I)
_POSTCODE_OUTWARD_STANDALONE = re.compile(r"^\s*([A-Z]{1,2}\d{1,2}[A-Z]?)\s*$", re.I)

_FULL_LIST_PAT = re.compile(
    r"\b(full|all|everything|entire|whole)\b.*\b(products?|items?|list|catalog|catalogue|range)\b",
    re.I,
)

_TEST_NOISE = {
    "test", "tester", "testing", "demo", "dmo", "tst",
    "test1", "test2", "test3",
    "hello", "hi", "hey", "yo", "there", "sup",
}

_GREETINGS = {
    "hello", "hi", "hey", "hiya", "yo", "sup", "salam", "salaam",
    "asalam", "assalam", "good morning", "good afternoon", "good evening",
}


def _collapse_spaces(s: str) -> str:
    return _RE_MULTI_SPACE.sub(" ", (s or "")).strip()


def _extract_postcode_anywhere(text: str) -> Optional[str]:
    if not text:
        return None
    s = text.strip().upper()

    m = _POSTCODE_FULL_IN_TEXT.search(s)
    if m:
        return f"{m.group(1)} {m.group(2)}"

    m2 = _POSTCODE_OUTWARD_STANDALONE.match(s)
    if m2:
        return m2.group(1)

    compact = re.sub(r"[^A-Z0-9]", "", s)
    return normalize_postcode(compact)


def _maybe_normalize_postcode_for_dispatch(user_text: str) -> str:
    t = (user_text or "").strip()
    if not t:
        return t

    pc = normalize_postcode(t)
    if pc:
        return pc

    compact = re.sub(r"\s+", "", t).upper()
    if " " not in compact and 5 <= len(compact) <= 8:
        suggestion = f"{compact[:-3]} {compact[-3:]}"
        pc2 = normalize_postcode(suggestion)
        if pc2:
            return pc2

    return t


def _is_postcode_like(text: str) -> bool:
    if not text:
        return False
    if normalize_postcode(text):
        return True
    if _POSTCODE_FULL_IN_TEXT.search(text.upper()):
        return True

    s = re.sub(r"\s+", "", text.strip().upper())
    if len(s) < 4 or len(s) > 8:
        return False
    letters = sum(ch.isalpha() for ch in s)
    digits = sum(ch.isdigit() for ch in s)
    return letters >= 2 and digits >= 1


def _looks_like_noise(text: str) -> bool:
    t = (text or "").strip().lower()
    if not t:
        return True
    if t in _TEST_NOISE:
        return True

    if len(t) <= 2 and t.isascii() and t.isalpha():
        return True

    return False


def _safe_list_strings(values: Any, limit: int = 12) -> List[str]:
    out: List[str] = []
    if not isinstance(values, list):
        return out
    for v in values[:limit]:
        s = str(v).strip()
        if s:
            out.append(s)
    return out


@dataclass
class MessageContext:
    tenant: str
    session_id: str
    channel: str
    metadata: Dict[str, Any]


class MessageHandler:
    def __init__(self, deps: HandlerDeps):
        self.deps = deps

        self.h_v5 = MessageHandlerV5(deps)
        self.h_v6 = MessageHandlerV6(deps)
        self.h_v7 = MessageHandlerV7(deps)

        self.analytics = deps.analytics
        self.crm = deps.crm
        self.memory = deps.memory
        self.overrides = deps.overrides
        self.sales_agent = SalesAgentPolicy(
            overrides=deps.overrides,
            catalog=deps.catalog,
            business_profile=deps.business_profile,
        )

    # ---------------------------------------------------------
    # MAIN ENTRYPOINT
    # ---------------------------------------------------------
    def handle(self, user_text: str, *, tenant: str, session_id: str, channel: str = 'web',
               metadata: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        from service.chat_diagnostics import turn_scope
        from service.business_read_cache import snapshot
        from service.telemetry_outbox import collect
        turn = getattr(self.memory, 'turn', None)
        storage = getattr(self.memory, 'storage', None)
        preview = (metadata or {}).get('preview_channel') if channel == 'test' else None
        delivery = preview if preview in ('whatsapp', 'phone') else channel
        with turn_scope(delivery, (metadata or {}).get('request_id', ''), session_id, tenant,
                        phone_created=(metadata or {}).get('phone_created')), \
                collect(tenant, channel, session_id), \
                snapshot(storage, tenant) if storage is not None else nullcontext(), \
                turn(session_id, channel=delivery) if turn else nullcontext():
            return self._handle_turn(user_text, tenant=tenant, session_id=session_id,
                                     channel=channel, metadata=metadata)

    def _handle_turn(
        self,
        user_text: str,
        *,
        tenant: str,
        session_id: str,
        channel: str = "web",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        from service.tenant_access import activation
        from service.chat_diagnostics import phase, emit
        with phase('activation'):
            if not activation(tenant)['active']:
                from service.tenant_access import unavailable_notice
                return {'reply': unavailable_notice(self.sales_agent.business_profile), 'intent': 'business_inactive'}
            from service.service_controls import blocked
            if blocked(tenant, channel):
                # Paused by the business or suspended by the platform: no AI runs.
                from service.tenant_access import unavailable_notice
                return {'reply': unavailable_notice(self.sales_agent.business_profile), 'intent': 'service_paused'}
        ctx = MessageContext(
            tenant=tenant,
            session_id=session_id,
            channel=channel,
            metadata=metadata or {},
        )

        user_text = (user_text or "").strip()
        user_text = _maybe_normalize_postcode_for_dispatch(user_text)

        from service.platform_offer_knowledge import offer_policy_unavailable
        if offer_policy_unavailable(tenant):
            # Without visibility metadata, stale FAQs, history and model answers
            # cannot be vetted. Directory facts have their own public source.
            handler = self.h_v7.request_copy()
            directory = handler.directory_answer(user_text)
            return {'reply': directory or 'Some business information is temporarily unavailable. Please try again shortly.',
                    'intent': 'store_info' if directory else 'information_unavailable'}

        with phase('session_read'):
            sess = self._load_session(ctx)
        emit('chat_context', history_messages=len(sess.get('conversation_history') or []))
        mode = self._decide_mode(ctx)

        rid = (
            (metadata or {}).get("rid")
            or (metadata or {}).get("request_id")
            or ctx.metadata.get("rid")
            or ctx.metadata.get("request_id")
            or "no_rid"
        )

        guarded = self._guard_input(user_text, sess=sess)
        if (guarded and mode == 'v7' and (channel == 'whatsapp' or
                (channel == 'test' and ctx.metadata.get('preview_channel') == 'whatsapp'))):
            from service.conversation_turns import _WA_YES
            history = sess.get('conversation_history') or []
            if _WA_YES.fullmatch(user_text) or (user_text.lower().rstrip('!.') == 'no'
                    and history and history[-1].get('role') == 'assistant' and '?' in history[-1]['content']):
                guarded = None
        if guarded is not None:
            guarded = self.sales_agent.guide(guarded, user_text=user_text, session=sess)
            from service.reply_formatting import readable_reply
            guarded['reply'] = readable_reply(str(guarded.get('reply') or ''))
            self._remember_turn(ctx, sess, user_text, guarded)
            self._save_session(ctx, sess, guarded)
            emit('chat_routed', route=guarded.get('intent', 'unknown'))
            logger.info(
                "DISPATCH_GUARDED tenant=%s channel=%s mode=%s rid=%s intent=%s session_present=%s text_len=%s",
                ctx.tenant, ctx.channel, mode, rid, guarded.get("intent"), bool(ctx.session_id), len(user_text),
            )
            self._telemetry(
                ctx,
                event_type="pipeline_turn",
                meta={
                    "mode": mode,
                    "rid": rid,
                    "intent": guarded.get("intent"),
                    "ok": True,
                    "guarded": True,
                    "channel": ctx.channel,
                },
            )
            return guarded

        logger.info(
            "DISPATCH tenant=%s channel=%s mode=%s rid=%s session_present=%s text_len=%s",
            ctx.tenant, ctx.channel, mode, rid, bool(ctx.session_id), len(user_text),
        )

        self._telemetry(
            ctx,
            event_type="pipeline_in",
            meta={"mode": mode, "rid": rid, "text_len": len(user_text)},
        )

        dispatch_mode = mode if mode in {"v5", "v6"} else "v7"
        factory = getattr(self.h_v7, 'request_copy', None)
        with phase('retrieval_runtime'):
            v7 = factory() if dispatch_mode == 'v7' and callable(factory) else self.h_v7
        preview = ctx.metadata.get('preview_channel') if ctx.channel == 'test' else None
        dispatch_ctx = replace(ctx, channel=preview) if preview in ('phone','whatsapp','email') else ctx
        with phase('dispatch'), usage_context(ctx.tenant, ctx.channel, dispatch_mode):
            if dispatch_mode == "v5":
                reply = self.h_v5.handle(user_text, ctx, sess)
            elif dispatch_mode == "v6":
                reply = self.h_v6.handle(user_text, ctx, sess)
            else:
                reply = v7.handle(user_text, dispatch_ctx, sess)

        logger.info(
            "DISPATCH_RESULT tenant=%s mode=%s rid=%s intent=%s keys=%s",
            ctx.tenant, mode, rid, reply.get("intent"), sorted(list(reply.keys())),
        )

        # The sales policy intentionally removes its private grounding marker.
        # Capture only real V7 validation before that presentation step; never
        # infer it from the route name, customer metadata or remembered state.
        validated_text = (reply.get('reply') if dispatch_mode == 'v7'
                          and reply.get('intent') == 'grounded_answer'
                          and isinstance(reply.get('agent'), dict)
                          and reply['agent'].get('_validated_grounded') is True else None)
        # Sales guidance adds an agent payload even to verbatim deterministic FAQs.
        # Preserve only exact curated answers that survive presentation unchanged.
        owner_fact = (reply.get('reply') if dispatch_mode == 'v7' and reply.get('intent') == 'faq'
                      and not reply.get('agent') and (reply.get('facts') or {}).get('source') == 'owner_faq' else None)
        phone_fact = (reply.get('reply') if dispatch_mode == 'v7' and dispatch_ctx.channel == 'phone'
                      and not reply.get('agent') and not reply.get('actions')
                      and (reply.get('intent'), (reply.get('facts') or {}).get('source')) in {
                          ('price_check', 'phone_service_price'), ('price_check', 'channel_catalogue_price'),
                          ('faq', 'phone_public_page'), ('faq', 'phone_public_info'),
                          ('vehicle_model_clarify', 'vehicle_model_question')} else None)
        contact_detail = (reply.get('reply') if dispatch_mode == 'v7' and reply.get('intent') == 'store_info'
                          and (reply.get('facts') or {}).get('source') == 'public_contact_detail' else None)
        discovery = None
        if dispatch_ctx.channel == 'phone' and validated_text and not reply.get('actions'):
            from service.phone_general_question import discovery_question
            discovery = discovery_question(validated_text, reply['agent'], sess.get('conversation_history'))
            if discovery:
                reply['reply'] = validated_text = discovery
        email_needs_human = (isinstance(reply.get('agent'), dict)
                             and reply['agent'].get('_response_kind') in {'refusal', 'clarification'})
        public_catalogue = validated_text and reply['agent'].pop('_public_catalogue_email', False) is True
        published_facts = reply['agent'].pop('_published_email_facts', '') if validated_text else ''
        cited_faq = reply['agent'].pop('_email_faq_question', None) if validated_text else None
        reply = self._validate_reply(reply, user_text, ctx, sess)
        reply = self.sales_agent.guide(reply, user_text=user_text, session=sess)
        if dispatch_mode == 'v7':
            reply = v7.finalize_navigation(reply, dispatch_ctx.channel)
        from service.platform_offer_knowledge import current_promotion_reply, current_promotion_knowledge
        reply['reply'] = current_promotion_reply(ctx.tenant, str(reply.get('reply') or ''))
        structured = {key: reply[key] for key in ('facts', 'items', 'actions', 'agent') if key in reply}
        clean = current_promotion_knowledge(ctx.tenant, structured)
        for key, value in structured.items():
            reply[key] = clean.get(key, [] if isinstance(value, list) else {})
        from service.reply_formatting import readable_reply, consultation_estimate
        reply['reply'] = readable_reply(consultation_estimate(str(reply.get('reply') or '')))
        if phone_fact and reply.get('reply') == phone_fact and not reply.get('actions'):
            options = reply['facts'].get('phone_service_options')
            if options:
                reply['agent'].update(last_offering_ids=options, selected_offering_id=None,
                                      phone_service_options=True)
        ticket = ctx.metadata.get('takeover')
        if ticket is not None:
            from service import staff_takeover
            if staff_takeover.interrupted(ctx.tenant, ctx.channel, ctx.session_id, ticket):
                # A person took this chat while the reply was being written. Leave
                # no trace of an answer the customer never receives.
                return {'reply': '', 'intent': staff_takeover.HANDLING}
        self._remember_turn(ctx, sess, user_text, reply)
        self._save_session(ctx, sess, reply)
        try:
            with phase('crm'):
                self._log_crm(ctx, user_text, reply)
        except Exception:
            # CRM is downstream of the accepted reply and conversation memory.
            # Its failure must not turn a completed answer into a failed request.
            emit('chat_optional_failure', phase='crm', outcome='reply_preserved')
            if reply.get('intent') == 'handoff_contact_captured':
                reply = {**reply, 'reply': "I couldn't save those contact details. Please try again or contact the business directly.",
                         'intent': 'handoff_failed', 'entities': {}, 'actions': []}
                self._remember_turn(ctx, sess, user_text, reply)
                self._save_session(ctx, sess, reply)
        emit('chat_routed', route=reply.get('intent', 'unknown'))

        self._telemetry(ctx, event_type='pipeline_out', meta={
            'mode': mode, 'rid': rid, 'intent': reply.get('intent'), 'reply_len': len(reply.get('reply') or '')})

        self._telemetry(ctx, event_type='pipeline_turn', meta={
            'mode': mode, 'rid': rid, 'intent': reply.get('intent'), 'ok': True, 'channel': ctx.channel})
        if dispatch_ctx.channel == 'phone' and email_needs_human and not (
                discovery and reply.get('reply') == validated_text and not reply.get('actions')):
            reply['_phone_needs_human'] = True
        if dispatch_ctx.channel == 'email' and email_needs_human:
            reply['_email_needs_human'] = True
        reply.pop('_validated_channel_answer', None)
        if phone_fact and reply.get('reply') == phone_fact and not reply.get('actions'):
            reply['_validated_channel_answer'] = True
        if (dispatch_ctx.channel in {'email','phone'} and owner_fact and reply.get('reply') == owner_fact
                and reply.get('intent') == 'faq'):
            reply['_validated_channel_answer'] = True
            if dispatch_ctx.channel == 'email':
                reply['_published_email_facts'] = owner_fact
        if (dispatch_ctx.channel in {'email', 'phone'} and contact_detail and reply.get('reply') == contact_detail
                and reply.get('intent') == 'store_info'):
            reply['_validated_channel_answer'] = True
            if dispatch_ctx.channel == 'email':
                reply['_published_email_facts'] = contact_detail
        if (dispatch_ctx.channel in {'email', 'phone'} and isinstance(validated_text, str)
                and reply.get('intent') == 'grounded_answer'
                and reply.get('reply') == readable_reply(consultation_estimate(validated_text))):
            reply['_validated_channel_answer'] = True
            if dispatch_ctx.channel == 'email' and published_facts:
                reply['_published_email_facts'] = current_promotion_reply(ctx.tenant, published_facts)
            if dispatch_ctx.channel == 'email' and public_catalogue:
                reply['_public_catalogue_email'] = True
            if dispatch_ctx.channel == 'email' and isinstance(cited_faq, str):
                reply['_email_faq_question'] = cited_faq
        return reply

    def _remember_turn(self, ctx, sess, user_text, reply):
        from service.conversation_memory import bounded_history
        config = sess.get('_memory_settings')
        history = list(sess.get('conversation_history') or [])
        history.extend([{'role': 'user', 'content': user_text[:4000]},
                        {'role': 'assistant', 'content': str(reply.get('reply') or '')[:4000]}])
        ttl = config['retention_minutes'] * 60 if config else DEFAULT_SESSION_TTL
        if not sess.get('conversation_first_message'):
            self.memory.set(ctx.session_id, 'conversation_first_message', user_text[:4000], ttl)
        else:
            self.memory.set(ctx.session_id, 'conversation_first_message', sess['conversation_first_message'], ttl)
        from service.grounded_conversation import _requirement
        statements = list(sess.get('conversation_customer_statements') or [])
        if _requirement(user_text):
            statements = [row for row in statements if row != user_text] + [user_text]
        self.memory.set(ctx.session_id, 'conversation_customer_statements', statements[-6:], ttl)
        facts = list(sess.get('conversation_customer_facts') or [])
        retired = (reply.get('agent') or {}).get('retired_requirements') or []
        candidates = [user_text] if _requirement(user_text) else re.split(r'(?<=[.!?])\s+|\n+', user_text)
        for quotation in candidates:
            if _requirement(quotation):
                facts = [row for row in facts if row != quotation] + [quotation]
        self.memory.set(ctx.session_id, 'conversation_customer_facts',
                        [row for row in facts if row not in retired][-32:], ttl)
        self.memory.set(ctx.session_id, 'conversation_history', bounded_history(history, config), ttl)

    # ---------------------------------------------------------
    # PRE-DISPATCH INPUT GUARD
    # ---------------------------------------------------------
    def _guard_input(self, user_text: str, *, sess: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        t = (user_text or "").strip()
        if not t:
            return {
                "reply": "Send a question about the business or tell me what you need help with.",
                "intent": "system_empty",
                "resolved": False,
                "facts": {},
                "entities": {},
            }

        if _is_postcode_like(t) or _POSTCODE_FULL_IN_TEXT.search(t.upper()):
            return None

        if _NEAREST_BRANCH_PAT.search(t):
            return None

        if _FULL_LIST_PAT.search(t):
            return None

        tl = _collapse_spaces(t).lower()

        if tl in _GREETINGS:
            return None

        if not any(character.isalnum() for character in t):
            return {
                "reply": "Type a question about the business or tell me what you need help with.",
                "intent": "system_clarify",
                "resolved": False,
                "facts": {"reason": "symbols_only"},
                "entities": {},
            }

        letters = sum(ch.isalpha() for ch in t)
        digits = sum(ch.isdigit() for ch in t)
        looks_like_short_code = (len(t) <= 8 and letters >= 2 and digits >= 2 and " " not in t)
        looks_like_gibberish = (
            t.isascii() and len(t) <= 5 and _RE_HAS_ALPHA.search(t) and digits == 0 and " " not in t and not _RE_WORD3.search(t)
        )

        if looks_like_short_code or looks_like_gibberish:
            return {
                "reply": (
                    "I didn't catch that.\n\n"
                    "Tell me what you need help with, ask about the business, "
                    "or share a postcode if you want to check delivery."
                ),
                "intent": "system_clarify",
                "resolved": False,
                "facts": {"reason": "nonsense_input"},
                "entities": {},
            }

        return None

    # ---------------------------------------------------------
    # MODE
    # ---------------------------------------------------------
    def _decide_mode(self, ctx: MessageContext) -> str:
        from service.ai_mode import tenant_mode
        return tenant_mode(self.overrides)

    # ---------------------------------------------------------
    # VALIDATION / SAFETY
    # ---------------------------------------------------------
    def _validate_reply(
        self,
        reply: Dict[str, Any],
        user_text: str,
        ctx: MessageContext,
        sess: Dict[str, Any],
    ) -> Dict[str, Any]:
        intent = (reply.get("intent") or "").strip()
        facts = reply.get("facts") or {}
        items = facts.get("items") or []

        text = (user_text or "").strip()
        lower = text.lower()

        requires_items = intent in {"browse_category", "search_product", "related_products"}
        if requires_items and not items:
            if _looks_like_noise(text):
                return {
                    "reply": (
                        "Tell me what you need help with. You can ask about the business, "
                        "browse its catalogue, or check delivery where it is offered."
                    ),
                    "intent": "system_clarify",
                    "resolved": False,
                    "facts": {"reason": "low_signal_input"},
                    "entities": {},
                }

            q = (
                (reply.get("entities") or {}).get("query")
                or (reply.get("entities") or {}).get("product_name")
                or text
            )
            return {
                "reply": (
                    f"I couldn’t find matches for **{q}**.\n\n"
                    "Try a different name, category, feature, or ask for the catalogue."
                ),
                "intent": "system_no_results",
                "resolved": False,
                "facts": {"reason": "no_items"},
                "entities": {},
            }

        return reply

    # ---------------------------------------------------------
    # SESSION
    # ---------------------------------------------------------
    def _load_session(self, ctx: MessageContext) -> Dict[str, Any]:
        return {
            '_memory_settings': self.memory.configuration() if hasattr(self.memory, 'configuration') else None,
            "conversation_history": self.memory.get(ctx.session_id, "conversation_history"),
            "conversation_first_message": self.memory.get(ctx.session_id, "conversation_first_message"),
            "conversation_customer_statements": self.memory.get(ctx.session_id, "conversation_customer_statements", []),
            "conversation_customer_facts": self.memory.get(ctx.session_id, "conversation_customer_facts", []),
            "conversation_facts": self.memory.get(ctx.session_id, "conversation_facts", {}),
            "postcode": self.memory.get(ctx.session_id, "postcode"),
            "nearest_branch_id": self.memory.get(ctx.session_id, "nearest_branch_id"),
            "last_category": self.memory.get(ctx.session_id, "last_category"),
            "last_sku": self.memory.get(ctx.session_id, "last_sku"),
            "last_intent": self.memory.get(ctx.session_id, "last_intent"),
            "last_product_query": self.memory.get(ctx.session_id, "last_product_query"),
            "last_items": self.memory.get(ctx.session_id, "last_items", []),
            "last_items_source": self.memory.get(ctx.session_id, "last_items_source", "catalog"),
            "last_product_names": self.memory.get(ctx.session_id, "last_product_names", []),
            "sales_agent": self.memory.get(ctx.session_id, "sales_agent", {}),
        }

    def _save_session(self, ctx: MessageContext, sess: Dict[str, Any], reply: Dict[str, Any]) -> None:
        config = sess.get('_memory_settings')
        ttl = config['retention_minutes'] * 60 if config else DEFAULT_SESSION_TTL
        facts = sess.get('conversation_facts')
        if isinstance(facts, dict) and facts:
            self.memory.set(ctx.session_id, 'conversation_facts', facts, ttl)
        entities = reply.get("entities") or {}
        facts = reply.get("facts") or {}
        items = facts.get("items") or []

        if isinstance(facts.get('search_meta'), dict):
            from service.reply_formatting import catalogue_reply_items
            # Numbered follow-ups may refer only to options the user saw.
            items = catalogue_reply_items(facts)

        if entities.get("postcode"):
            self.memory.set(ctx.session_id, "postcode", entities["postcode"], ttl)

        nearest_id = (facts.get("branch") or {}).get("nearest", {}).get("id")
        if nearest_id:
            self.memory.set(ctx.session_id, "nearest_branch_id", nearest_id, ttl)

        if entities.get("category"):
            self.memory.set(ctx.session_id, "last_category", entities["category"], ttl)

        if entities.get("sku"):
            self.memory.set(ctx.session_id, "last_sku", entities["sku"], ttl)

        if reply.get("intent"):
            self.memory.set(ctx.session_id, "last_intent", reply["intent"], ttl)

        agent = reply.get("agent")
        if isinstance(agent, dict):
            self.memory.set(
                ctx.session_id,
                "sales_agent",
                {
                    **({'wa_activity': sess['_wa_activity']} if sess.get('_wa_activity') else {}),
                    **({'advice_turns': sess['_advice_turns']} if sess.get('_advice_turns') else {}),
                    "stage": agent.get("stage"),
                    "objective": agent.get("objective"),
                    "next_action": agent.get("next_action"),
                    "qualification_index": agent.get("qualification_index"),
                    "qualification_pending": bool(agent.get("qualification_pending")),
                    "qualification_complete": bool(agent.get("qualification_complete")),
                    **{key:agent[key] for key in (
                        'intent', 'offering_ids', 'last_offering_ids', 'selected_offering_id',
                        'requirements', 'retired_requirements', 'navigation_ids',
                        'qualification_answers', 'qualification_declined', 'qualification_paused',
                        'phone_service_options',
                    ) if key in agent},
                },
                ttl,
            )

        product_query = entities.get("product_name")
        if product_query:
            self.memory.set(ctx.session_id, "last_product_query", product_query, ttl)

        if items:
            item_skus = []
            item_names = []
            for it in items[:12]:
                if not isinstance(it, dict):
                    continue
                sku = str(it.get("sku") or it.get("id") or it.get("code") or "").strip()
                name = str(it.get("name") or it.get("title") or "").strip()
                if sku:
                    item_skus.append(sku)
                if name:
                    item_names.append(name)

            if item_skus:
                self.memory.set(ctx.session_id, "last_items", item_skus, ttl)
                knowledge = facts.get("business_knowledge")
                source = "business_core" if isinstance(knowledge, dict) and knowledge.get("source") == "business_core" else "catalog"
                self.memory.set(ctx.session_id, "last_items_source", source, ttl)
            if item_names:
                self.memory.set(ctx.session_id, "last_product_names", item_names, ttl)

            # fallback category from first returned item if plan didn’t set one
            if not entities.get("category"):
                first_cat = None
                first = items[0] if items else {}
                if isinstance(first, dict):
                    first_cat = first.get("category") or first.get("category_id") or first.get("_category_id")
                if first_cat:
                    self.memory.set(ctx.session_id, "last_category", str(first_cat), ttl)

    # ---------------------------------------------------------
    # CRM
    # ---------------------------------------------------------
    def _log_crm(self, ctx: MessageContext, user_text: str, reply: Dict[str, Any]) -> None:
        if ctx.channel == "test":
            return
        entities = reply.get("entities") or {}
        lead = self.crm.upsert_lead(
            ctx.tenant,
            name=entities.get("name"),
            phone=entities.get("phone"),
            email=entities.get("email"),
            channel=ctx.channel,
            session_id=ctx.session_id,
            tags=[reply.get("intent")] if reply.get("intent") else None,
            # Email content has its own owner-configured retention in the hub.
            # Keep CRM engagement/contact metadata without a second mail archive.
            messages=[] if ctx.channel == 'email' else [
                {"from": "user", "text": user_text}, {"from": "assistant", "text": reply.get("reply")}],
        )
        try:
            from service.owner_notifications import notify
            intent = str(reply.get("intent") or "")
            if lead.get("created"):
                notify(ctx.tenant, "new_lead", str(lead.get("id") or ctx.session_id),
                       "A new customer conversation was saved in your workspace.")
            if intent in {"human_handoff", "handoff_contact_captured"}:
                notify(ctx.tenant, "human", str(lead.get("id") or ctx.session_id) + ":" + intent,
                       "A customer asked to speak with a person. Review the conversation in your workspace.")
        except Exception:
            pass
        analytics_lead_id = self._analytics_lead_id(ctx)

        try:
            combined = getattr(self.analytics, 'upsert_lead_session', None)
            if callable(combined):
                combined(tenant=ctx.tenant, lead_id=analytics_lead_id, session_id=ctx.session_id,
                         phone=entities.get('phone'), name=entities.get('name'))
                return
            # Preserve compatibility with existing custom analytics adapters.
            if hasattr(self.analytics, "upsert_lead"):
                self.analytics.upsert_lead(
                    tenant=ctx.tenant,
                    lead_id=analytics_lead_id,
                    phone=entities.get("phone"),
                    name=entities.get("name"),
                )
            if hasattr(self.analytics, "set_lead_session"):
                self.analytics.set_lead_session(
                    tenant=ctx.tenant,
                    lead_id=analytics_lead_id,
                    session_id=ctx.session_id,
                )
        except Exception as exc:
            from service.chat_diagnostics import emit
            emit('chat_optional_failure', phase='lead_analytics', error_type=type(exc).__name__)

    @staticmethod
    def _analytics_lead_id(ctx: MessageContext) -> str:
        channel = (ctx.channel or "web").strip().lower()
        prefix = "wa" if channel == "whatsapp" else "web"
        session_id = (ctx.session_id or "unknown").strip() or "unknown"
        return session_id if session_id.startswith(prefix + ":") else f"{prefix}:{session_id}"

    # ---------------------------------------------------------
    # TELEMETRY (safe)
    # ---------------------------------------------------------
    def _telemetry(self, ctx: MessageContext, *, event_type: str, meta: Dict[str, Any]) -> None:
        if ctx.channel == "test":
            return
        if not event_type:
            return
        if event_type in _KPI_EVENT_TYPES:
            return
        if not event_type.startswith("pipeline_"):
            return

        try:
            from service.telemetry_outbox import defer
            if defer(event_type, meta):
                return
            fn = getattr(self.analytics, "log_event", None)
            if not callable(fn):
                return

            meta_json = json.dumps(meta or {}, separators=(",", ":"), ensure_ascii=False)
            fn(
                tenant=ctx.tenant,
                channel=ctx.channel,
                session_id=ctx.session_id,
                event_type=event_type,
                lead_id=None,
                meta_json=meta_json,
            )
        except Exception as exc:
            from service.chat_diagnostics import emit
            emit('chat_optional_failure', phase='telemetry', error_type=type(exc).__name__)

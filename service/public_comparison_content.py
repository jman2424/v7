"""Factual comparison pages contrasting V7 Agents with alternative website enquiry workflows."""

from __future__ import annotations

from typing import TypedDict

from service.plan_catalog import (
    format_gbp,
    public_ai_credit_prices,
    SETUP_ASSISTANCE_PENCE,
    public_plans,
)
from service.public_site_content import Solution


class ComparisonRow(TypedDict):
    dimension: str
    v7: str
    alternative: str


class ComparisonPage(Solution):
    alternative_label: str
    comparison_rows: list[ComparisonRow]
    cta_topic: str


def _live_plan_band() -> str:
    plans = public_plans()
    parts = [f"{plan['name']} (£{plan['monthly_pence'] // 100}/month)" for plan in plans]
    return ", ".join(parts[:-1]) + " and " + parts[-1] if len(parts) > 1 else "".join(parts)


def _live_starter_gbp() -> int:
    for plan in public_plans():
        if plan["id"] == "starter":
            return plan["monthly_pence"] // 100
    return public_plans()[0]["monthly_pence"] // 100


def _live_business_gbp() -> int:
    for plan in public_plans():
        if plan["id"] == "business":
            return plan["monthly_pence"] // 100
    return public_plans()[0]["monthly_pence"] // 100


def _live_scale_gbp() -> int:
    for plan in public_plans():
        if plan["id"] == "scale":
            return plan["monthly_pence"] // 100
    return public_plans()[-1]["monthly_pence"] // 100


def public_comparisons() -> dict[str, ComparisonPage]:
    """Build comparison pages dynamically so GBP plan figures always match plan_catalog.py."""
    starter = _live_starter_gbp()
    business = _live_business_gbp()
    scale = _live_scale_gbp()
    min_topup = format_gbp(min(row['subtotal_pence'] for row in public_ai_credit_prices()))
    setup_gbp = SETUP_ASSISTANCE_PENCE // 100
    plan_band = _live_plan_band()

    return {
        "/compare/v7-vs-live-chat": {
            "title": "V7 Agents vs Traditional Live Chat Software | Vertex Seven",
            "description": "Compare V7 Agents AI assistant with traditional human live chat: coverage hours, response consistency, GBP pricing, staff workload and handoffs.",
            "label": "V7 vs live chat",
            "h1": "V7 Agents vs traditional live chat for business websites",
            "intro": (
                "Traditional live chat connects a visitor directly to a person sitting at an agent console. "
                "V7 Agents puts your managed catalogue, FAQs, branch hours, and policies into an AI assistant "
                "that answers routine questions first and passes exceptions to your team. Both tools solve "
                "website enquiries, yet they demand very different staffing and operational commitments."
            ),
            "quick_answer": (
                f"Traditional live chat depends on staff being online to reply and falls back to an offline inbox after hours. "
                f"V7 Agents ({plan_band}, with included monthly AI credit and extra prepaid credit from {min_topup}) answers recurring product, "
                "FAQ, and policy questions from your managed workspace at any hour while credit is funded, then hands complex issues to staff."
            ),
            "audience": "For UK business owners weighing human-staffed live chat desks against an AI website assistant.",
            "alternative_label": "Traditional live chat",
            "cta_topic": "comparison",
            "comparison_rows": [
                {
                    "dimension": "Out-of-hours replies",
                    "v7": "Replies to configured product, FAQ, and policy questions at any hour while prepaid AI credit and provider availability hold.",
                    "alternative": "Depends on rostered operators; becomes an offline ticket or email form once staff log off.",
                },
                {
                    "dimension": "Staffing model",
                    "v7": "One owner or small team maintains facts in the workspace and follows up on submitted enquiries or escalations.",
                    "alternative": "Requires concurrent human operators to monitor queues so visitors do not abandon mid-session.",
                },
                {
                    "dimension": "Pricing structure",
                    "v7": f"Flat monthly workspace plans ({plan_band}) with included monthly AI credit; extra prepaid credit from {min_topup}; optional setup help £{setup_gbp} once.",
                    "alternative": "Commonly priced per operator seat per month, alongside the payroll cost of staffing the chat rota.",
                },
                {
                    "dimension": "Policy & price consistency",
                    "v7": "Draws from one centrally managed catalogue, branch table, and FAQ set; updates apply across conversations immediately.",
                    "alternative": "Depends on individual agent training, internal notes, and canned macros staying current.",
                },
                {
                    "dimension": "Sensitive disputes & live exceptions",
                    "v7": "Must hand off complaints, refunds, and private account edits to a human via configured contact paths. On Business and Scale, staff can also take over the website or WhatsApp chat and reply themselves.",
                    "alternative": "A trained human agent can judge edge cases, verify identity, and act immediately in back-office tools.",
                },
                {
                    "dimension": "Channel expansion",
                    "v7": f"Every plan includes website chat and WhatsApp. Business adds email. Scale adds experimental phone calling. Starter is £{starter}/month, Business £{business}/month with staff chat takeover, and Scale £{scale}/month with team-number or browser handover.",
                    "alternative": "Many live chat tools focus on browser chat first and charge extra modules or seats for omnichannel queues.",
                },
                {
                    "dimension": "Failure behaviour",
                    "v7": "Paid model replies pause if prepaid AI credit runs low; saved business knowledge remains accessible and no overage invoice is raised.",
                    "alternative": "Queues back up when traffic spikes above rostered capacity, increasing wait times for every waiting visitor.",
                },
            ],
            "sections": [
                {
                    "heading": "Queue staffing vs managed knowledge",
                    "paragraphs": [
                        "Human live chat shines when a visitor reaches an informed staff member within seconds. The operational hurdle is keeping that promise during lunch breaks, busy shop floors, evenings, and weekends. When a small business installs live chat without a dedicated desk, visitors often type a question, wait two minutes, and leave.",
                        "V7 Agents approaches the same moment differently. Instead of routing every opening question to a human queue, it reads the structured catalogue, delivery rules, opening hours, and FAQs stored in your workspace. Routine questions receive a direct reply grounded in your records, while quote, callback, or complaint requests move cleanly to your team.",
                    ],
                },
                {
                    "heading": "How the cost models compare",
                    "paragraphs": [
                        f"V7 Agents uses transparent GBP tiers: Starter is £{starter}/month for website chat and WhatsApp (1 location, 2 staff accounts), Business is £{business}/month adding email (5 locations, 5 staff accounts), and Scale is £{scale}/month adding experimental phone calling (15 locations, 15 staff accounts). Each paid month includes AI credit, a 14-day trial includes £1 of free AI credit, extra packs start from {min_topup}, and optional one-time setup assistance is £{setup_gbp}.",
                        "Traditional live chat software varies widely by vendor, so we do not quote competitor list prices here. The larger economic factor is usually seat count multiplied by operator hours: software licence fees sit alongside the staff time spent watching an open chat queue rather than fulfilling orders or speaking with confirmed leads.",
                    ],
                },
                {
                    "heading": "When traditional live chat is the stronger choice",
                    "paragraphs": [
                        "Choose human-staffed live chat when your visitors regularly need real-time account troubleshooting, live order amendments, refunds, or high-empathy dispute handling—and you already employ trained support operators to staff the console during peak demand.",
                        "An AI assistant should never pretend to inspect a private order or issue a refund unless a verified integration is built and authorised. Where immediate human judgement is the core product, a staffed live chat desk remains hard to beat.",
                    ],
                },
                {
                    "heading": "When V7 Agents fits better—or works alongside your desk",
                    "paragraphs": [
                        "V7 Agents fits retail stores, service businesses, and multi-branch companies whose staff cannot sit behind a live chat console all day. Visitors still get immediate help comparing options, checking Sunday branch hours, confirming delivery coverage, or hearing about a current offer, and staff receive structured quote or callback requests with full conversation context. On Business and Scale, a person can take over the chat when a live reply is needed.",
                        "Many teams keep standard phone or email support for account exceptions while letting V7 handle repetitive pre-sales discovery. Because V7 pauses paid AI calls rather than issuing surprise overage bills, spending stays bounded by your chosen prepaid credit.",
                    ],
                },
            ],
            "steps": [
                {
                    "title": "Audit your last 30 enquiries",
                    "description": "Count how many asked for published facts (prices, hours, delivery, service scope) versus private account actions.",
                },
                {
                    "title": "Check your real staffing hours",
                    "description": "Map when visitors browse your site against when a staff member can reliably answer live chat within 60 seconds.",
                },
                {
                    "title": "Test handoff clarity",
                    "description": "Verify that complex requests reach a monitored inbox or phone line with the context your team needs to reply once.",
                },
            ],
            "caution": (
                "Published by Vertex Seven, the provider of V7 Agents. This comparison reflects architectural differences "
                "and V7's public GBP pricing, not an independent review of specific live chat vendors. AI output can be "
                "incorrect; maintain accurate workspace facts and keep a human contact path for sensitive or account-specific requests."
            ),
        },
        "/compare/v7-vs-generic-chatbots": {
            "title": "V7 Agents vs Generic Prompt-Wrapper Chatbots | Vertex Seven",
            "description": "Compare V7 Agents with generic prompt-wrapper chatbots: structured catalogues, sales playbooks, tenant isolation, prepaid credit and brand fit.",
            "label": "V7 vs generic chatbots",
            "h1": "V7 Agents vs generic prompt-wrapper chatbots",
            "intro": (
                "Many lightweight website chatbots wrap a single system prompt and a bulk website scrape around "
                "a language model. That setup can look impressive in a five-minute test, then struggle once prices "
                "change, branches have different hours, or a buyer wants a concrete next step. V7 Agents separates "
                "structured business records, sales playbooks, approved links, and brand controls inside one workspace."
            ),
            "quick_answer": (
                "Generic prompt-wrapper chatbots rely on a free-text prompt or raw web scrape with little separation between facts, "
                "tone, and customer actions. V7 Agents stores structured catalogues, FAQs, branch policies, sales playbooks, and "
                "approved destination buttons in a multi-tenant workspace, backed by transparent prepaid GBP AI credit."
            ),
            "audience": "For teams comparing commercial AI assistant workspaces against single-prompt widget builders.",
            "alternative_label": "Generic prompt-wrapper chatbots",
            "cta_topic": "comparison",
            "comparison_rows": [
                {
                    "dimension": "Knowledge structure",
                    "v7": "Separate managed screens for products or services, prices, FAQs, delivery areas, branches, current offers, and optional import of up to 20 public HTTPS pages.",
                    "alternative": "Usually one free-text prompt box plus unstructured PDF or URL dumps where conflicting facts are hard to untangle.",
                },
                {
                    "dimension": "Fact vs tone separation",
                    "v7": "Facts live in catalogue and policy records while conversation goals, qualification questions, and wording sit in the sales playbook.",
                    "alternative": "Factual edits and behavioural instructions are mixed in one prompt, risking regressions whenever you tweak copy.",
                },
                {
                    "dimension": "Customer next steps",
                    "v7": "Configured approved destination links (product, checkout, booking, support) plus enabled quote, callback, and native consultation forms.",
                    "alternative": "Typically plain text replies; URLs can drift or be guessed unless manually hardcoded into prompt rules.",
                },
                {
                    "dimension": "Brand presentation",
                    "v7": "Ten visual widget layouts, custom six-digit hex colours with readable contrast fallback, logo or avatar, greeting, and live test preview.",
                    "alternative": "Often a single fixed bubble layout with one accent colour and limited mobile preview controls.",
                },
                {
                    "dimension": "Usage cost transparency",
                    "v7": f"Plans from £{starter}/month include AI credit each paid month; extra prepaid credit from {min_topup} uses a token usage ledger; paid calls pause when credit is exhausted.",
                    "alternative": "Frequently bundled into opaque 'message credit' buckets with unpredictable overages or hard lockouts.",
                },
                {
                    "dimension": "Session memory & isolation",
                    "v7": "Configurable active session memory window per business, strict tenant isolation, and no owner privileges exposed to public chat.",
                    "alternative": "Memory limits and multi-company data boundaries vary widely and are rarely configurable per business.",
                },
                {
                    "dimension": "Multi-channel readiness",
                    "v7": f"Every plan includes website chat and WhatsApp. Business adds email. Scale adds experimental phone calling. Staff chat takeover starts on Business (£{business}/month). Scale is £{scale}/month.",
                    "alternative": "Commonly limited to a single web embed, requiring separate tools for email, WhatsApp, or voice.",
                },
            ],
            "sections": [
                {
                    "heading": "Structured records beat a bloated system prompt",
                    "paragraphs": [
                        "When every product price, Sunday exception, and return window lives inside one long prompt paragraph or scraped PDF, updating a single item becomes guesswork. A language model seeing an old promotional banner alongside a newer FAQ has no reliable signal for which statement is current.",
                        "V7 Agents keeps customer-facing facts in dedicated workspace records—products or services, FAQs, branch locations, and delivery policies—and treats imported public web pages (up to 20 HTTPS pages) strictly as reviewed supporting excerpts. When a price changes or a line is discontinued, you edit one record and test immediately.",
                    ],
                },
                {
                    "heading": "Deliberate next steps instead of invented links",
                    "paragraphs": [
                        "A commercial assistant should never guess a checkout URL or tell a visitor an appointment is booked when nothing was recorded. Generic prompt wrappers frequently generate plausible-looking links or reassuring promises that your team never sees.",
                        "In V7 Agents, businesses register approved destinations for product, checkout, booking, and support pages, and explicitly enable only the quote, callback, or consultation forms their staff will actually process. Opening a form does not submit it, and a consultation slot is confirmed only after a valid customer submission.",
                    ],
                },
                {
                    "heading": "Visible token economics instead of hidden caps",
                    "paragraphs": [
                        f"V7 includes AI credit with each paid month of the platform subscription ({plan_band}): £10 on Starter and Business, £20 on Scale. Unused included credit does not roll over. Extra processing credit can be purchased in packs from {min_topup}. Your workspace displays available models, token rates, and usage history so you can see how conversation length and model choice affect spend.",
                        "If prepaid credit cannot cover the next paid request, paid model calls pause automatically while saved business knowledge remains available. Automatic recharge is off unless explicitly authorised, eliminating surprise end-of-month overage charges.",
                    ],
                },
                {
                    "heading": "When a generic prompt wrapper is good enough",
                    "paragraphs": [
                        "If you are prototyping an internal side project, experimenting on a single personal blog, or testing whether an LLM can summarise one static document, a lightweight prompt wrapper can be faster to throw together for an afternoon experiment.",
                        "Once real customers rely on your prices, branch hours, and enquiry routing—especially across multiple staff members or locations—a structured multi-tenant workspace like V7 Agents is far easier to audit, update, and trust.",
                    ],
                },
            ],
            "steps": [
                {
                    "title": "Run a conflict test",
                    "description": "Change one price and one opening hour, then check how fast each platform reflects the update without rewriting prompt text.",
                },
                {
                    "title": "Probe an unknown policy",
                    "description": "Ask about a refund exception or out-of-area delivery to verify the bot declines cleanly instead of inventing an answer.",
                },
                {
                    "title": "Inspect the full cost ledger",
                    "description": "Compare transparent token usage and pause behaviour against bundled message caps and overage penalties.",
                },
            ],
            "caution": (
                "Published by Vertex Seven, the provider of V7 Agents. Architectural traits of generic prompt wrappers "
                "vary by product. Even with structured knowledge, AI replies can be wrong; businesses must maintain "
                "current records, test edge cases, and review customer enquiries."
            ),
        },
        "/compare/v7-vs-contact-forms": {
            "title": "V7 Agents vs Static Website Contact Forms | Vertex Seven",
            "description": "Compare V7 Agents with static website contact forms: visitor questions answered upfront, lead qualification context, setup effort and GBP cost.",
            "label": "V7 vs contact forms",
            "h1": "V7 Agents vs static website contact forms",
            "intro": (
                "A static contact form is the simplest way to put an enquiry box on a website, and almost every "
                "business should keep one. The limitation is that a form cannot answer a single question before "
                "asking for the visitor's email address. V7 Agents answers straightforward product and policy "
                "questions in-session, then opens an enabled enquiry form only when human follow-up is genuinely needed."
            ),
            "quick_answer": (
                "Static contact forms collect fixed fields and force every visitor to wait for an email reply—even for basic "
                "price, coverage, or opening-hour checks. V7 Agents answers those routine questions immediately from your "
                "managed knowledge and attaches the conversation context when a visitor submits an enabled quote, callback, or consultation form."
            ),
            "audience": "For service firms and online retailers comparing plain enquiry forms with conversational intake.",
            "alternative_label": "Static contact forms",
            "cta_topic": "comparison",
            "comparison_rows": [
                {
                    "dimension": "Pre-enquiry questions",
                    "v7": "Answers questions on pricing, specs, delivery coverage, and branch hours immediately before asking for contact details.",
                    "alternative": "Cannot answer anything until a staff member reads the submission and replies by email or phone.",
                },
                {
                    "dimension": "Qualification depth",
                    "v7": "Asks follow-up questions configured in your sales playbook—such as budget, project scope, or preferred branch.",
                    "alternative": "Fixed field list; adding too many fields increases drop-off, while too few leaves staff chasing basic details.",
                },
                {
                    "dimension": "Context received by staff",
                    "v7": "Workspace retains the submitted request alongside conversation context so staff do not repeat earlier questions.",
                    "alternative": "Delivers only what the visitor typed into a single message box, often missing product names or constraints.",
                },
                {
                    "dimension": "Direct software cost",
                    "v7": f"Monthly platform plans ({plan_band}) with included monthly AI credit; extra prepaid credit from {min_topup}; optional setup help £{setup_gbp} once.",
                    "alternative": "Usually included free with a CMS or website builder, with minimal hosting overhead.",
                },
                {
                    "dimension": "Structured next actions",
                    "v7": "Offers approved product or checkout buttons, quote and callback forms, and V7-native consultation slot requests when enabled.",
                    "alternative": "Sends one generic email notification regardless of whether the visitor wanted a product link or a consultation.",
                },
                {
                    "dimension": "Multi-branch routing",
                    "v7": "Identifies the visitor's branch or delivery area first and applies location-specific opening hours, delivery rules and current offers.",
                    "alternative": "Relies on dropdown selectors or manual triage by whoever monitors the shared inbox.",
                },
                {
                    "dimension": "Formal or legal submissions",
                    "v7": "Designed for conversational discovery and enabled enquiry capture; not a replacement for formal document upload portals.",
                    "alternative": "Ideal when every submission requires identical mandatory fields, file attachments, or signed policy checkboxes.",
                },
            ],
            "sections": [
                {
                    "heading": "Answering the blocker before asking for an email",
                    "paragraphs": [
                        "Many website visitors hesitate to fill out a contact form because they only need one quick clarification: whether a service covers their postcode, whether a product fits a tight space, or which branch opens on Sunday. Waiting half a day for an email reply slows down a decision they were ready to make on the spot.",
                        "V7 Agents clears those factual hurdles inside the same page visit using your managed catalogue, FAQs, and branch details. Visitors who simply needed a product link or policy rule can move straight to an approved destination page without creating extra inbox work for your team.",
                    ],
                },
                {
                    "heading": "Richer enquiries without a 15-field form",
                    "paragraphs": [
                        "Static forms face an unavoidable design compromise: ask only for name, email, and message and your staff spend two emails chasing basic scope details; add twelve mandatory dropdowns and busy buyers close the tab.",
                        "Because V7 Agents follows your configured sales playbook, it asks only the qualification questions relevant to what the visitor just described—such as intended use, location, or budget. When the visitor chooses to submit an enabled quote, callback, or consultation form, your team sees both the form fields and the conversation context in the workspace.",
                    ],
                },
                {
                    "heading": "When a static contact form is all you need",
                    "paragraphs": [
                        "A plain contact form is often the right standalone tool if your website receives only a handful of enquiries a week, your budget does not justify monthly software spend, or every intake requires fixed legal fields and document attachments.",
                        "Static forms also require no AI credit monitoring and never misstate a policy—they simply pass the visitor's message straight to your inbox.",
                    ],
                },
                {
                    "heading": "Why most businesses keep both on the site",
                    "paragraphs": [
                        "Deploying V7 Agents does not mean deleting your contact page. In fact, Vertex Seven recommends keeping a clear human contact path on every website—both for visitors who prefer direct email and as a dependable fallback if paid AI credit pauses or an enquiry involves private account records.",
                        "Used together, V7 Agents handles interactive discovery and structured pre-qualification, while your contact form remains the always-available direct route to your team.",
                    ],
                },
            ],
            "steps": [
                {
                    "title": "Review your inbox replies",
                    "description": "Check how many contact-form emails you answer each week with the same facts about prices, hours, or coverage.",
                },
                {
                    "title": "Pick three qualification details",
                    "description": "List the three facts your team always asks in a first reply (such as location, scope, or preferred product).",
                },
                {
                    "title": "Keep a direct fallback",
                    "description": "Run V7 Agents alongside your existing contact page and confirm both enquiry routes reach a responsible owner.",
                },
            ],
            "caution": (
                "Published by Vertex Seven, the provider of V7 Agents. Adding conversational chat does not guarantee "
                "higher enquiry volume or sales conversion. Visitors must still submit enabled forms themselves, AI "
                "responses can be inaccurate, and your team remains responsible for reviewing and following up on requests."
            ),
        },
    }


def get_comparison_page(slug_or_path: str) -> ComparisonPage | None:
    """Return a live comparison page by slug (e.g. 'v7-vs-live-chat') or route path."""
    if not slug_or_path:
        return None
    path = slug_or_path if slug_or_path.startswith("/") else f"/compare/{slug_or_path}"
    return public_comparisons().get(path)


COMPARISON_PAGES: dict[str, ComparisonPage] = public_comparisons()

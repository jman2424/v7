"""Public brand facts; no account, tenant or provider-login information."""
from service.public_site_content import Solution
from service.plan_catalog import PUBLIC_AI_TOPUP_PENCE, VAT_PERCENT, vat_percent, public_plans


def _plan_prices() -> str:
    if not vat_percent():
        return '; '.join(f"{plan['name']} £{plan['monthly_pence'] // 100}/month, with £{plan['setup_pence'] // 100} optional one-time assistance"
                         + (" (coming soon)" if not plan['purchasable'] else "")
                         for plan in public_plans())
    return "; ".join(
        f"{plan['name']} £{plan['monthly_pence'] // 100}/month before VAT "
        f"(£{plan['monthly_pence'] * (100 + VAT_PERCENT) / 10000:.2f}/month including {VAT_PERCENT}% VAT, where applicable), "
        f"with £{plan['setup_pence'] // 100} optional one-time assistance before VAT "
        f"(£{plan['setup_pence'] * (100 + VAT_PERCENT) / 10000:.2f} including {VAT_PERCENT}% VAT, where applicable)"
        + (" (coming soon)" if not plan['purchasable'] else "")
        for plan in public_plans()
    )


def _prepaid_processing() -> str:
    def values(multiplier=100):
        amounts = [f'£{pence * multiplier / 10000:.2f}'.removesuffix('.00') for pence in PUBLIC_AI_TOPUP_PENCE]
        return ', '.join(amounts[:-1]) + ' or ' + amounts[-1]

    if not vat_percent():
        return f'AI processing credit is purchased separately: pay {values()} for the same amount of credit. No AI credit is included in the monthly subscription.'
    return (f'AI processing credit is purchased separately: {values()} before VAT '
            f'({values(100 + VAT_PERCENT)} including {VAT_PERCENT}% VAT, where applicable). '
            'No AI credit is included in the monthly subscription.')


SETUP_GUIDE: Solution = {
    "title": "V7 Agents Setup Guide: Prepare, Test & Launch | Vertex Seven",
    "description": "Prepare business knowledge, run realistic enquiry tests and launch a branded website chatbot with this step-by-step V7 Agents setup guide.",
    "label": "Setup guide",
    "h1": "From business knowledge to a useful customer conversation",
    "intro": "A practical guide to preparing and testing V7 Agents for your business website. The examples below are fictional demonstrations, not customer testimonials or measured results.",
    "quick_answer": "Save your HTTPS website in Business profile. In Data Sources & Sync, choose a CSV or JSON price list and build a first draft. Review the pages and prices before you apply them. Test the assistant privately, then install the widget on your approved website.",
    "audience": "For online retailers, service businesses and teams managing multiple branches.",
    "sections": [
        {"heading": "How much time should I set aside?", "paragraphs": [
            "First draft — allow 5 to 10 minutes once you have workspace access, a public website and a clean price list. Include name and price columns for up to 180 items. V7 reads up to six public pages for this draft. Untick anything you want to leave out and check existing prices before applying changes.",
            "Website chat — allow 2 to 4 hours in total for review, testing and installation if you can edit the website. Larger catalogues or a developer handoff can take longer.",
            "WhatsApp — allow 1 to 3 weeks if your business number or provider still needs approval. With an approved number, you can proceed directly to connection and testing. These are planning estimates and may vary.",
        ]},
        {"heading": "Start with facts your team can maintain", "paragraphs": [
            "Prepare your current products or services, prices, FAQs, delivery rules, opening hours and contact details. Include conditions and exceptions: where delivery is available, when a quote needs review, and which questions your team must handle.",
            "Use the business workspace to maintain this information. Keep private credentials and unnecessary customer details out of the knowledge you supply. Choose a conversation goal your team can fulfil, such as helping a visitor compare products or requesting a callback.",
        ]},
        {"heading": "Connect public knowledge and useful next steps", "paragraphs": [
            "If useful, import up to 20 public pages from the HTTPS website saved in your business profile. Check the excerpts before relying on them and refresh the import when those pages change. This supplements your managed catalogue, FAQs and policies; it does not continuously synchronise the whole website or connect private order records.",
            "Add approved destinations for product details, checkout, booking or support, with a clear label and purpose for each. Enable only the quote, callback or consultation request forms your team can fulfil. Test where each link opens and what a successful submission looks like. A suggested link or an opened form is not a completed purchase, submitted request or confirmed appointment.",
        ]},
        {"heading": "Retail demonstration: narrow the choice", "paragraphs": [
            "Fictional catalogue: a compact desk lamp costs £35 and has adjustable warm light. A customer asks, ‘Which lamp fits a small desk?’ A useful response explains the known size and lighting features, then asks about the customer's needs before recommending it.",
            "Test ‘Can you deliver tomorrow?’ separately. If your policy does not confirm a delivery date, the assistant should explain the published delivery rules and offer the configured contact path. A product recommendation must not invent stock availability or promise an unverified arrival date.",
            "Continue the fictional conversation with ‘My budget is now £25’ and then a question about returns. Check that a cheaper option is suggested only if your catalogue contains one, the changed budget is respected, and the returns answer uses your policy rather than restarting the product list. If the visitor chooses an item, check the approved product or checkout link before asking them to complete the purchase on your website.",
        ]},
        {"heading": "Service demonstration: qualify an enquiry", "paragraphs": [
            "Fictional service: a design studio offers website consultations, with final prices provided after reviewing scope. A visitor asks, ‘How much is a new website?’ A useful conversation asks about the work needed and explains the quote process instead of inventing a fixed price.",
            "Configure the details needed for follow-up and explain what happens next. A request for a consultation is not a confirmed booking unless a working booking integration actually confirms it. Test the handoff using a contact route your team monitors.",
        ]},
        {"heading": "Multi-branch demonstration: identify the location", "paragraphs": [
            "Fictional business: one branch opens on Sundays and another does not. When a visitor asks about Sunday opening, the assistant should identify the branch before answering from its supplied hours.",
            "Check ambiguous location names, temporary opening changes and enquiries outside the supplied service area. Maintain branch-specific facts so a visitor receives the policy for the location they need.",
        ]},
        {"heading": "Test before embedding on your website", "paragraphs": [
            "Use the widget section to test a known fact, missing information, an out-of-scope request and a request needing your team. Compare answers with your source material. Try follow-up questions, a changed product choice and a declined callback. Check the welcome message, brand colours, mobile layout and contact links. Select a supported model and check the prepaid AI credit balance when testing model-powered replies; saved-knowledge fallback is available when paid processing cannot run.",
            "The workspace provides generated embed instructions and owner install guides for WordPress, Shopify, Wix and Squarespace. Optional one-time assistance is a paid add-on. Many owners can paste the snippet themselves; website editing and custom development are separate. Configure the approved website origin. Test on the actual website before launch. Knowledge configuration does not automatically connect payments, inventory or booking systems. WhatsApp is included from the Business plan and experimental phone calling is included in Scale; both need their own Meta or Twilio provider setup and your own business phone number. Phone numbers, number rental and provider charges are separate and are not covered by prepaid AI credit.",
        ]},
        {"heading": "Review actual conversations after launch", "paragraphs": [
            "Review available conversation and enquiry records in your authorised workspace. Look for unanswered questions, unclear next steps and outdated facts, then update the relevant business information and retest.",
            "Start with what you can observe. These demonstrations are acceptance criteria, not evidence of increased sales. Publish customer stories or reviews only when they exist and you have permission to use them.",
        ]},
    ],
    "steps": [
        {"title": "Prepare", "description": "Collect accurate business facts and decide which enquiries require human follow-up."},
        {"title": "Test", "description": "Try the fictional scenarios with your own facts and check the responses against them."},
        {"title": "Launch and review", "description": "Embed on an approved website, verify the contact path and maintain the knowledge as your business changes."},
    ],
    "caution": "AI responses can be incorrect. Arrange authorised workspace access and a working provider configuration before launch. The examples are fictional and do not represent existing customers, testimonials or guaranteed outcomes.",
}


ABOUT: Solution = {
    "title": "About Vertex Seven | V7 Agents for Business Websites",
    "description": "Vertex Seven provides V7 Agents, a configurable AI sales assistant for business websites. Learn about the product, UK online service, setup and pricing.",
    "label": "About Vertex Seven",
    "h1": "Vertex Seven, the brand behind V7 Agents",
    "intro": "Vertex Seven provides V7 Agents: an AI sales assistant platform for business websites. Vertex Seven is the brand and V7 Agents is the product. Our official website is vertex-seven.com. We operate online and serve businesses across the United Kingdom, without in-person customer appointments.",
    "quick_answer": "Vertex Seven is a UK online software brand providing V7 Agents, a configurable AI sales and support assistant platform for business websites. Plans cover website chat, email, WhatsApp from Business, and experimental phone on Scale, with GBP monthly pricing and separate prepaid AI credit.",
    "audience": "For retailers, online stores, service businesses and companies with multiple branches.",
    "sections": [
        {"heading": "What does V7 Agents do?", "paragraphs": [
            "V7 Agents helps website visitors explore products or services, ask questions about business policies, and find a useful next step. Businesses configure the information behind the conversation: catalogue, prices, FAQs, opening hours, branches, delivery rules and contact paths.",
            "The product includes a business management workspace and an embeddable website chat widget. Teams can tailor response tone, conversation goals, welcome messages, colours and widget appearance, then test customer questions before publishing.",
        ]},
        {"heading": "How does it fit different business models?", "paragraphs": [
            "A retailer can configure product information and delivery policies. A service business can explain its services and collect enquiries. A multi-branch company can supply branch details and opening hours. Each business supplies its own facts and chooses customer actions that its team can fulfil.",
            "Quotes, callbacks, consultation slots and other customer actions depend on configuration. Listing a service does not automatically connect a booking system, payment service or shop inventory. WhatsApp is included from Business and experimental phone calling is included in Scale. Both require a configured Meta or Twilio connection and your own business phone number; number rental and provider charges are separate.",
        ]},
        {"heading": "What does the platform cost?", "paragraphs": [
            _plan_prices() + ". Prices are in GBP, with final payable totals also displayed. Every plan includes the website agent; Business adds email and WhatsApp; Scale adds experimental phone calling. Messages are limited by prepaid AI credit rather than a fixed cap. " + _prepaid_processing() + " WhatsApp usage is measured by AI processing cost rather than a fixed number of messages. One-time assistance is an optional add-on, paid separately, and does not repeat with the monthly subscription.",
            "Paid AI requests across website and WhatsApp pause when the available prepaid AI credit cannot safely cover a request or its cost is unknown; saved business knowledge remains available. Owners choose one-time prepaid top-ups; automatic recharge is off unless explicitly authorised and available on the platform; there are no automatic overage invoices. WhatsApp requires a configured provider connection. WhatsApp numbers are not included: number rental and WhatsApp provider charges are separate and are not covered by prepaid AI credit. Review the homepage comparison and final checkout totals before purchasing.",
        ]},
        {"heading": "What should a business test before launch?", "paragraphs": [
            "Try a known product or service question, a policy question, an enquiry needing your team, a request outside your business knowledge, and a question with missing details. Check that the answers match your source information and that the next step is something your business can actually provide.",
            "AI responses can be incorrect. Your team remains responsible for accurate business information, important decisions and customer follow-up. Product descriptions and illustrative conversations on this website are not customer testimonials or guarantees of sales results.",
        ]},
    ],
    "steps": [
        {"title": "Explore the product", "description": "Read the public solution pages and sample conversation on the homepage. No account is needed to explore them."},
        {"title": "Arrange onboarding", "description": "Apply with a verified email. We review your business before you can pay. If approved, choose an available plan in your workspace. Joining an existing business requires its owner’s approval."},
        {"title": "Configure and launch", "description": "Add current business knowledge, test typical enquiries and embed the widget on your approved website."},
    ],
    "caution": "Vertex Seven is an online-only business. This page describes the public V7 Agents product; it does not expose company workspaces, customer conversations or account information. The service needs onboarding and a working provider configuration.",
}

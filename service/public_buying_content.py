"""Public buying guidance grounded in V7's configured product and price catalogue."""
from service.plan_catalog import SETUP_ASSISTANCE_PENCE, format_gbp, public_ai_credit_prices, public_included_credit_summary, public_plans
from service.public_brand_content import _prepaid_processing
from service.public_site_content import Solution


def _pricing_quick_answer() -> str:
    plans = ', '.join(
        f"{plan['name']} (£{plan['monthly_pence'] // 100}/month: {plan['channel_summary'].replace('phone (experimental)', 'experimental phone calling')})"
        for plan in public_plans()
    )
    min_topup = format_gbp(min(row['subtotal_pence'] for row in public_ai_credit_prices()))
    setup_gbp = SETUP_ASSISTANCE_PENCE // 100
    return (
        f"V7 Agents monthly plans are {plans}. "
        f"{public_included_credit_summary()} Extra prepaid AI top-ups start from {min_topup}, "
        f"and optional one-time setup assistance is £{setup_gbp}."
    )


def public_pricing() -> Solution:
    return {
        'title': 'V7 Agents Pricing: Plans & Prepaid AI Credit | Vertex Seven',
        'description': 'Compare V7 Agents Starter, Business and Scale plans in GBP, optional one-time setup help, separate prepaid AI credit and WhatsApp provider costs.',
        'label': 'Pricing',
        'h1': 'V7 Agents pricing, with every cost explained',
        'intro': 'Compare the platform subscription, included AI credit, optional one-time assistance and extra AI processing costs before choosing a plan. Every plan includes website chat and WhatsApp. Business adds email. Scale adds experimental phone calling. The plans also differ in locations, team size and service level.',
        'quick_answer': _pricing_quick_answer(),
        'audience': 'GBP pricing for businesses choosing an AI sales assistant. Each plan includes monthly AI credit, and a 14-day trial includes £1 of free AI credit.',
        'sections': [
            {'heading': 'Which plan should you choose?', 'paragraphs': [
                'Start with the comparison above: count the branches or service areas you need to configure and the staff who need workspace access, then check which customer channels are included. The business owner is separate from the staff allowance. A higher plan does not automatically connect a shop, booking system or other external service.',
                'All plans include business analytics, subject to account permissions. Channel access, locations and staff allowances distinguish the packages.',
            ]},
            {'heading': 'How much does AI processing cost?', 'paragraphs': [
                _prepaid_processing(),
                'There is no guaranteed number of messages per top-up. Input includes business instructions and conversation context; output is the generated reply. A message may require more than one model call. Longer conversations, longer replies and the selected model change the cost. Applicable cached-token pricing is recorded separately from ordinary input pricing.',
                'Your workspace shows available models, their prices, the usage ledger and the remaining balance. Paid model requests pause when credit cannot safely cover the next request or its cost is unknown. Saved business knowledge remains available. Purchased credit carries forward; automatic recharge is optional and requires explicit authorisation and platform availability; no automatic overage charge is made.',
            ]},
            {'heading': 'What is separate from the monthly plan?', 'paragraphs': [
                'One-time assistance is an optional add-on shown separately from the monthly subscription. Each paid month includes AI credit; extra processing credit can be bought separately. WhatsApp needs a suitable business number and a configured provider connection; number rental and Meta or provider messaging fees are additional costs outside V7 credit.',
                'If you need access to customer orders, stock, a payment provider or an external booking system, discuss the specific integration and permissions before buying. Importing public website information does not connect private customer records or enable every business action.',
            ]},
            {'heading': 'Can you change or cancel a subscription?', 'paragraphs': [
                'The business owner can review eligible plan changes and cancellations in the Subscription section of the workspace. Stripe presents the final review. An eligible plan change may include a prorated charge or credit, which Stripe shows before confirmation.',
                'Cancellation stops renewal at the end of the current billing period. Opening the review does not cancel the plan; the owner must confirm in Stripe. Cancellation does not automatically refund earlier payments or prepaid AI credit. Existing invoices remain in payment history.',
            ]},
        ],
        'steps': [
            {'title': 'Compare the total', 'description': 'Include monthly subscription, any optional assistance, AI processing and any separate WhatsApp provider costs.'},
            {'title': 'Check the fit', 'description': 'Confirm your locations, staff access, business knowledge and required integrations.'},
            {'title': 'Review before paying', 'description': 'Your workspace and final Stripe checkout show the prices and terms that apply to your purchase.'},
        ],
        'caution': 'AI output can be incorrect. Plan prices do not guarantee a number of replies, a sales result or uninterrupted service. Keep business knowledge current and test your required workflows before launch.',
    }


BUYING_GUIDE: Solution = {
    'title': 'How to Choose a Website Chatbot: Buyer Guide | Vertex Seven',
    'description': 'Evaluate website chatbots with a practical buyer checklist covering business knowledge, session memory, token costs, integrations and handoff.',
    'label': 'Website chatbot buying guide',
    'h1': 'How to choose a website chatbot for your business',
    'intro': 'A useful comparison starts with your customer questions and the work your team needs to finish. Use this checklist to evaluate a website chatbot with your own business information, rather than judging only a polished demo.',
    'quick_answer': 'Choose a website chatbot by testing every candidate with your own prices, policy exceptions, and follow-up questions rather than a sales demo. Verify how unknown questions are handled, whether actions are links or live integrations, and what happens when AI usage credit runs out.',
    'audience': 'For business owners comparing AI chatbots for retail, online stores and service enquiries. The example questions below are a test plan, not customer results.',
    'sections': [
        {'heading': '1. Pick one customer job to test', 'paragraphs': [
            'Choose a concrete starting point: helping a visitor compare products, explaining a delivery policy or gathering the details needed for a quote. Write down what a successful next step looks like and who in your team will handle it. Broad promises to automate everything are difficult to evaluate against real work.',
            'For a product comparison, provide the current catalogue, prices and important differences. For a service enquiry, provide eligibility, service areas, required details and the route to a human. Ask the provider to demonstrate the same job with your supplied information.',
        ]},
        {'heading': '2. Check both known and missing information', 'paragraphs': [
            'Prepare a question with a clear answer in your knowledge, one with an exception and one your source does not answer. For example: “What does this service include?”, “Does that apply outside your usual service area?” and “Can you guarantee availability tomorrow?” The assistant should distinguish a published fact from an unknown detail.',
            'For website imports, ask which pages are included, how updates are refreshed and what happens when a page conflicts with a managed policy. Public website retrieval does not prove access to private orders, live inventory or customer accounts. In V7, imported public pages supplement managed business knowledge and need review and refresh.',
        ]},
        {'heading': '3. Test follow-up questions in the same conversation', 'paragraphs': [
            'Try this sequence: “I need an option for a small team”; “My budget is lower than I first thought”; “Which of those fits that budget?” Check whether the assistant uses the earlier context and asks a useful question when a detail is missing. Also test a greeting and an unrelated question so ordinary conversation does not produce a random sales script.',
            'Check the boundary as well: start a new conversation and verify that another visitor does not receive the previous visitor’s details. Ask how history is retained, who can access it and whether returning-customer memory needs a verified identity. Remembering one session and identifying a returning customer are separate capabilities.',
        ]},
        {'heading': '4. Separate a suggested action from a completed action', 'paragraphs': [
            'Ask the chatbot to open a quote request, find an order or change a booking. Establish whether it offers a website button, opens a form or actually updates an authorised business system. The wording should match the result: opening a form is not submitting it, and a request is not a confirmed booking.',
            'For an action that changes data, test permissions, customer identity, confirmation, repeated clicks and provider failure. Get the integration requirements in writing before depending on order changes, refunds or other private account operations. V7 provides configured website destinations and enabled enquiry flows; further business-system access depends on the integration and permissions available.',
        ]},
        {'heading': '5. Compare the complete cost', 'paragraphs': [
            'Compare the subscription and any optional assistance separately from usage. Ask whether usage is billed by messages, conversations or model tokens, whether context counts, which model is used and whether one customer turn can trigger several paid calls. Ask for the exact behaviour when the budget runs out.',
            'For V7, each paid month includes AI credit for the plan, and extra prepaid credit can be bought if needed. There is no fixed message cap. Automatic recharge requires explicit authorisation and platform availability. Website and WhatsApp share the credit balance. WhatsApp numbers and provider fees are separate. Compare real conversations of different lengths rather than assuming that every message costs the same.',
        ]},
        {'heading': '6. Check the customer and team experience', 'paragraphs': [
            'Test the live widget on a phone and with a keyboard. Check that text remains readable, links have clear labels, buttons open the intended destination and error messages explain the next step. Verify that your team can update an answer without changing application code.',
            'Before launch, submit a test enquiry, find it in the workspace and have a team member complete the follow-up. Keep a short record of failed questions, fix the underlying knowledge or workflow and rerun the same sequence after a change. A successful demo is a starting point for this process, not proof of reliability in every conversation.',
        ]},
    ],
    'steps': [
        {'title': 'Bring your evidence', 'description': 'Use current prices, policies and realistic customer questions in every comparison.'},
        {'title': 'Run the same test', 'description': 'Include follow-ups, missing facts, budget limits and one required business action.'},
        {'title': 'Check the outcome', 'description': 'Review the answer, actual action, team handoff and usage cost together.'},
    ],
    'caution': 'This guide is published by Vertex Seven, the provider of V7 Agents. It describes evaluation questions and V7’s public capabilities, not an independent ranking of providers or a guarantee of customer outcomes.',
}

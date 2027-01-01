"""Public setup resources describing implemented capabilities and their boundaries."""
from service.public_site_content import Solution


RESOURCE_PAGES: dict[str, Solution] = {
    '/integrations': {
        'title': 'V7 Integrations: Website Chat & Enquiry Forms | Vertex Seven',
        'description': 'See how V7 connects website chat, staff takeover, enquiry forms, owner Twilio and Resend accounts, WhatsApp and experimental phone handover.',
        'label': 'Integrations',
        'h1': 'Connect V7 to your business workflows',
        'intro': 'Start with the channel your customers use and the task you want to finish. V7 provides website chat, configurable enquiry flows and authorised management access. Each connection has its own setup and permissions; adding a website address does not connect every system your business uses.',
        'quick_answer': 'V7 Agents connects via an embeddable website chat widget, approved destination buttons, native quote, callback, and consultation forms, and optional Meta or Twilio setups for WhatsApp and experimental phone. Every plan includes website chat and WhatsApp. Business adds email. Scale adds experimental phone calling. On Business and Scale, owners and chosen staff can take over website and WhatsApp chats. Owners can connect their own Twilio or Resend accounts within the limits below. It does not currently complete payments, refunds, order changes, or external calendar changes.',
        'audience': 'For business owners checking integration requirements before setup or purchase.',
        'sections': [
            {'heading': 'Website chat and approved destinations', 'paragraphs': [
                'The workspace provides the embed snippet and owner install guides for WordPress, Shopify, Wix and Squarespace. Optional one-time assistance is a paid add-on. Many owners can paste the snippet themselves on a website they control and approve its origin. Website editing and custom development are separate. Configure the widget name, branding, greeting and business knowledge. Test on the actual website, including a phone, before sharing it with visitors.',
                'Approved destinations let the assistant offer a button to a relevant product, checkout, booking or support page. A visitor clicking a button opens that destination; it does not prove that an order, payment or booking was completed there.',
            ]},
            {'heading': 'WhatsApp needs a provider connection', 'paragraphs': [
                'Every plan includes website chat and WhatsApp. Business adds email. Scale adds experimental phone calling. WhatsApp and phone also require an eligible business number and a configured Meta or Twilio provider connection. Number rental and provider messaging or calling charges are separate from the V7 subscription and AI credit.',
                'Confirm number eligibility and provider configuration during onboarding, then test inbound messages and replies. Website chat works independently of WhatsApp. A plan purchase alone does not finish provider setup. On Business and Scale, the owner and staff they allow can take over a website or WhatsApp chat, reply in that same chat and hand it back to the AI.',
            ]},
            {'heading': 'Connect your own Twilio or Resend account', 'paragraphs': [
                'Where the plan includes the channel, an owner can connect their own Twilio account for WhatsApp or experimental phone calling, or their own Resend account for support email. V7 checks that the number or sending address belongs to that account before saving the connection.',
                'The Twilio number must already send callbacks to V7. A phone number must already support voice. A Resend domain must already be verified and able to send and receive. V7 does not buy numbers, register WhatsApp senders, or change other webhooks on the account. Meta WhatsApp remains an operator-configured connection. Connecting an account does not skip plan, HTTPS, background-worker or permission checks, and it does not replace a managed route already assigned by the operator.',
            ]},
            {'heading': 'Experimental phone handover on Scale', 'paragraphs': [
                'Scale includes experimental phone calling. When a live call is in progress, the owner can transfer it to a saved team number, or answer it in the browser when that option is configured. Browser answering needs HTTPS, microphone permission and the documented voice key. A transfer rings for a limited time; if nobody answers, a caller still on the line can leave a message.',
                'Phone handover is experimental and is not included on Starter or Business. Regular staff do not gain phone access from chat takeover. Number rental and Twilio calling charges stay separate from the V7 plan and prepaid AI credit.',
            ]},
            {'heading': 'Enquiries and V7-native consultation bookings', 'paragraphs': [
                'When enabled by the business, the assistant can open quote, callback or consultation forms. A customer must submit the form successfully to create a request. Consultation slots come from the business configuration; a confirmed appointment requires a successful slot submission.',
                'V7-native booking management can be enabled so customers use their private booking-management link to cancel or move an eligible consultation to an available configured slot. This changes the V7 booking, not an appointment in an external calendar. Keep the private link private and provide a staff contact for exceptions.',
            ]},
            {'heading': 'Optional management connections', 'paragraphs': [
                'If you need to connect another app to manage your business information, ask us before buying. API and ChatGPT/MCP setup depends on what is enabled for your business and the permissions you grant. It is not needed for website chat.',
                'Management access is separate from customer-facing chat. A business owner connecting a management client does not give anonymous visitors access to private orders, account details or administrative tools. Review the actual permissions and available operations in your workspace.',
            ]},
            {'heading': 'External orders, refunds and calendars', 'paragraphs': [
                'If you need live order lookup, a refund or a change in an external booking system, specify the system and required operation before depending on it. Public website import supplies information; it does not authenticate a customer or grant access to private records.',
                'Ask which connector is implemented, which identity checks apply and how success or failure is reported. V7 chat does not currently complete payments, refunds, order changes or external calendar changes. Use an approved website destination or staff handoff for those tasks.',
            ]},
        ],
        'steps': [
            {'title': 'Name the task', 'description': 'Identify the channel, destination system and precise information or change required.'},
            {'title': 'Confirm access', 'description': 'Check the implemented connection, account permissions and customer verification requirements.'},
            {'title': 'Test the result', 'description': 'Verify a successful request, an unavailable option and a provider failure in the connected workflow.'},
        ],
        'caution': 'Integration availability depends on configuration and permissions. A link, saved business record or imported page is not evidence of a live connection to another service. Confirm required operations before purchasing or publishing.',
    },
    '/guides/business-knowledge': {
        'title': 'Business Knowledge & Website Import Guide | Vertex Seven',
        'description': 'Prepare V7 agent knowledge from catalogues, FAQs and up to 20 public HTTPS pages. Learn refresh steps, session memory controls and launch checks.',
        'label': 'Business knowledge guide',
        'h1': 'Give your AI agent accurate business knowledge',
        'intro': 'Useful answers begin with clear source information. Put the facts that determine a customer decision into managed business records, then use public website imports to add supporting detail. Review the resulting answers whenever your prices, services or policies change.',
        'quick_answer': 'V7 Agents answers customer enquiries using managed catalogue items, FAQs, branch records, and delivery policies, optionally supplemented by importing up to 20 public HTTPS pages from your saved website. Keep core prices and policies in managed screens and refresh imports after site updates.',
        'audience': 'For owners and authorised staff preparing and maintaining a V7 business workspace.',
        'sections': [
            {'heading': 'Start with the facts customers need', 'paragraphs': [
                'Add products or services with clear names, descriptions and prices where applicable. Include differences between options, availability information, locations or service areas, opening hours, delivery rules and contact paths. Explain when a price is fixed and when a customer needs a quote.',
                'Use managed FAQs and business rules for important conditions and exceptions. Keep the agent tone and sales goals separate from factual promises. A friendly style must not introduce an unapproved discount, guarantee or service.',
            ]},
            {'heading': 'Import relevant public website pages', 'paragraphs': [
                'Save your business website as a public HTTPS address in the business profile. The website import can collect up to 20 public pages from that configured host, within its content limits. Private accounts, local network addresses and pages behind sign-in are not sources for this import.',
                'The importer extracts page text; it does not automatically connect your shop database, authenticate customers or read private orders. Relevant excerpts supplement managed business knowledge. It is a bounded import rather than continuous synchronisation of the whole website.',
            ]},
            {'heading': 'Review sources and refresh changes', 'paragraphs': [
                'Check the imported pages and the answers they support. Remove or correct stale information at its source, keep important prices and policies in the management screens, and refresh the website import after publishing relevant website changes.',
                'If two sources disagree, correct the conflict instead of expecting the assistant to guess. Test a clear factual question, a policy exception and something your information does not answer. The response should distinguish the supplied facts from missing details and offer a suitable contact path.',
            ]},
            {'heading': 'Use conversation memory for follow-ups', 'paragraphs': [
                'Conversation memory helps the assistant use earlier messages in the same session. Workspace settings let you choose how much previous conversation the assistant can use and for how long. These settings bound what earlier context is available; they are not permanent customer identity or a substitute for managed company knowledge.',
                'Including more previous text can increase model input cost. Longer replies, the selected model and additional calls also affect usage. Review the usage ledger with realistic conversations before increasing context limits. Changing active memory duration does not delete separately retained conversation or audit records.',
            ]},
            {'heading': 'Keep a small launch checklist', 'paragraphs': [
                'Ask what the business sells, compare two real offerings, ask a follow-up and test a missing fact. Define a harmless preference in one conversation and ask about it later in the same session. Start another session to check that the previous visitor’s details do not appear.',
                'Open an approved website button and submit an enabled enquiry form yourself. Confirm the destination and the recorded outcome. Repeat the same checks after changing knowledge, the model or an integration, and have your team review important replies.',
            ]},
        ],
        'steps': [
            {'title': 'Prepare managed facts', 'description': 'Add current offerings, prices, FAQs, policies, locations and contact paths.'},
            {'title': 'Import and review', 'description': 'Import your public HTTPS website and inspect the supporting information.'},
            {'title': 'Refresh and retest', 'description': 'Update changed facts, refresh relevant pages and rerun realistic customer questions.'},
        ],
        'caution': 'AI answers can be wrong even when source information is available. Keep private customer data out of public website content and involve your team when an enquiry needs verification or judgement.',
    },
    '/security': {
        'title': 'V7 Security: Access, Memory & Data Handling | Vertex Seven',
        'description': 'Review V7 business account roles, tenant isolation, active session memory, AI provider processing and data retention boundaries before launching.',
        'label': 'Security and data handling',
        'h1': 'Understand access and data handling in V7',
        'intro': 'A customer conversation, a business workspace and a management integration have different access needs. This overview explains the implemented boundaries and the questions your business should resolve before launch. It complements the privacy notice and does not replace your business’s own policies.',
        'quick_answer': 'V7 Agents separates each business behind authenticated workspace roles and tenant boundaries so public website chat never inherits owner privileges. Active session memory is configurable per company, while retained conversation, enquiry, and audit records are managed separately.',
        'audience': 'For business owners reviewing how customer information and management access are used.',
        'sections': [
            {'heading': 'Business accounts and tenant boundaries', 'paragraphs': [
                'Workspace access requires authentication and an assigned business role. Business data and permitted operations are scoped to the company associated with that access. Owners and authorised staff use the management workspace; visitors use the public customer chat experience.',
                'Review team membership and permissions when people join, change responsibilities or leave. Administrative API and MCP access follows its own authorisation checks. Public chat does not inherit an owner’s management privileges.',
            ]},
            {'heading': 'Conversation context and stored records are different', 'paragraphs': [
                'Active conversation memory is scoped to the business and session. Its configurable history and duration limits control which earlier messages can be supplied for a follow-up. They do not establish a verified returning-customer identity.',
                'Conversation history, enquiries, usage information and security records may be retained separately for authorised review. Expiring active memory does not automatically erase those records or provider-held data. Confirm the retention process and the applicable privacy information before collecting customer details.',
            ]},
            {'heading': 'AI providers and connected services', 'paragraphs': [
                'When paid AI is enabled, the configured provider receives the input needed for that model request, which can include instructions, relevant business information and conversation context. Connected channel or payment providers process information needed for their respective services.',
                'Review the privacy notice for provider categories and check the actual configuration and processing arrangements with the operator. This page does not assert a specific processing location, certification, contractual guarantee or zero-retention setting.',
            ]},
            {'heading': 'Customer requests and private booking links', 'paragraphs': [
                'Enabled enquiry forms collect the details needed for the stated request. Opening a form does not submit it. Give customers a clear explanation of the purpose, the information required and how your team follows up.',
                'A private management link can authorise access to an eligible V7-native booking when that feature is enabled. Customers should not share that link publicly. Private account operations in other systems require their own implemented integration, verification and permission checks.',
            ]},
            {'heading': 'Before you publish', 'paragraphs': [
                'Check who can access the workspace, what the agent is allowed to do, which providers are enabled and what personal information your forms request. Confirm the controller and privacy contact, the purposes for processing and the retention process with the operator.',
                'Use the Privacy and Cookies links for the platform notices. Each business remains responsible for its own customer-facing information and processing decisions. Contact the business handling the conversation for a request about its customer records; contact Vertex Seven about platform account questions.',
            ]},
        ],
        'steps': [
            {'title': 'Review access', 'description': 'Check business roles, team membership and integration permissions.'},
            {'title': 'Map the information', 'description': 'Identify what conversations, forms and connected providers need to process.'},
            {'title': 'Confirm the process', 'description': 'Agree privacy information, retention and the route for customer requests before launch.'},
        ],
        'caution': 'This is a product overview, not a security certification or a guarantee of regulatory compliance. Ask for verified contractual and operational details where your business requires them.',
    },
    '/guides/business-use-cases': {
        'title': 'AI Chatbot Workflows for Retail & Services | Vertex Seven',
        'description': 'Plan practical V7 chatbot workflows for retail, service enquiries, consultations and multi-branch teams, with required facts and launch checks.',
        'label': 'Business use cases',
        'h1': 'Choose a useful chatbot workflow for your business',
        'intro': 'Start with a recurring customer question and a clear next step your team can support. A retailer may need product comparisons; a service business may need a complete enquiry; a multi-location company may need accurate branch guidance. Configure the knowledge and action around that job.',
        'quick_answer': 'Businesses deploy V7 Agents across four core workflows: guiding retail product comparisons, capturing structured service quote or callback requests, booking configured native consultation slots, and routing multi-branch opening-hour or coverage enquiries to the right location.',
        'audience': 'Planning guidance for retail and service businesses. These are workflow suggestions, not customer case studies or measured results.',
        'sections': [
            {'heading': 'Retail: help a shopper compare options', 'paragraphs': [
                'Prepare current catalogue descriptions, meaningful differences, prices and delivery or collection policies. Ask customers about the intended use and relevant preferences, then help them compare suitable offerings using those supplied facts.',
                'Offer an approved product or checkout destination for the next step. Confirm that the selected page belongs to the intended item. A website import or saved stock field is not proof of live inventory, a reserved item or a completed order.',
            ]},
            {'heading': 'Services: gather a useful quote or callback request', 'paragraphs': [
                'Define the service scope, areas covered, pricing basis and the details staff need before following up. Explain which work has a published price and which requires assessment. Configure a short set of useful questions rather than requesting unnecessary personal information.',
                'Enable the appropriate enquiry flow and check the submitted request in the workspace. Make clear that a quote request is not an accepted quotation or a commitment to perform the work. Assign a team contact and a realistic follow-up process.',
            ]},
            {'heading': 'Consultations: guide an eligible appointment request', 'paragraphs': [
                'Configure the consultation slots and explain what the appointment covers. Test an available slot, one that has already been taken and an incomplete form. Only report confirmation after a successful submission.',
                'If native booking management is enabled, verify the private management link and the available rescheduling or cancellation options. A V7 consultation is separate from an appointment in another calendar unless an actual integration connects them.',
            ]},
            {'heading': 'Multiple locations: point customers to the right branch', 'paragraphs': [
                'Keep branch names, opening hours, contact paths and applicable delivery or service areas current. Distinguish a physical location from a service area, and state when a rule applies only to one branch.',
                'Test a customer who names a branch, one who provides only an area and one outside your coverage. The assistant should ask for the missing detail or use the configured contact route instead of inventing a location or promising service.',
            ]},
            {'heading': 'Measure completion and review failures', 'paragraphs': [
                'Choose an outcome you can verify: opening the correct product page, receiving a complete enquiry or confirming an eligible native booking. Review the conversation, recorded request and usage cost together. A button click is evidence of navigation, not a sale.',
                'Keep failed questions and incomplete handoffs in a short review list. Correct the relevant source or workflow, then repeat the check. Expand to another use case once your team can maintain the first one reliably.',
            ]},
        ],
        'steps': [
            {'title': 'Choose one job', 'description': 'Pick a recurring enquiry with a clear customer and team outcome.'},
            {'title': 'Configure the facts and action', 'description': 'Provide the relevant knowledge and enable only the next steps your team supports.'},
            {'title': 'Verify and improve', 'description': 'Review completed requests, incorrect answers and processing costs before expanding.'},
        ],
        'caution': 'Results depend on your information, configuration and team follow-up. V7 does not guarantee sales, staff savings or successful outcomes, and additional business-system operations need an implemented connection.',
    },
}

def _install_guide(platform: str, page_title: str, description: str, steps: list[str], fallback: str) -> Solution:
    return {
        'title': page_title,
        'description': description,
        'label': f'{platform} install',
        'h1': f'Add V7 chat to your {platform} website',
        'intro': f'These steps are for a business owner using {platform}. Copy the snippet from your V7 workspace after you approve the published website address.',
        'quick_answer': f'Approve your {platform} website in the V7 workspace, copy the floating chat script, paste it using the {platform} site-wide code tool, publish, and send a test message on the live site.',
        'audience': f'For {platform} owners installing V7 website chat.',
        'sections': [
            {'heading': 'Before you start', 'paragraphs': [
                'Sign in to the V7 console, open Website widget, and save the exact published website address. Copy the floating chat script. The code contains a public company identifier, never an API key.',
                fallback,
            ]},
            {'heading': f'{platform} steps', 'paragraphs': steps},
            {'heading': 'Check the live website', 'paragraphs': [
                'Open the published site on a phone, start a chat and confirm the conversation appears in Conversations. If the chat does not appear, check the approved address, republish, and use the Implementation troubleshooting steps in the workspace.',
            ]},
        ],
        'steps': [
            {'title': 'Approve the website', 'description': 'Save the exact live address in Website widget settings.'},
            {'title': 'Paste the snippet', 'description': f'Add the copied script with the {platform} site-wide code tool.'},
            {'title': 'Test on the live site', 'description': 'Publish, send a test message and confirm it appears in the workspace.'},
        ],
        'caution': 'V7 does not log into your website builder or install the chat for you. Optional setup assistance does not include website installation.',
    }


RESOURCE_PAGES.update({
    '/guides/install-website-chat': {
        'title': 'Install V7 Website Chat Without Coding | Vertex Seven',
        'description': 'Step-by-step owner install guides for adding V7 website chat to WordPress, Shopify, Wix and Squarespace without writing code or hiring a developer.',
        'label': 'Website install',
        'h1': 'Install V7 chat on the website you already use',
        'intro': 'Most owners can add the chat themselves. Approve the live website address in the V7 workspace, copy the snippet, then follow the guide for your site builder.',
        'quick_answer': 'Approve your published website in the V7 workspace, copy the floating chat script, paste it with your site builder’s site-wide code tool, publish, and send a test message. Guides are available for WordPress, Shopify, Wix and Squarespace.',
        'audience': 'For business owners installing website chat without a developer.',
        'sections': [
            {'heading': 'Choose your website builder', 'paragraphs': [
                'Use the WordPress guide if your site is on WordPress.com or a WordPress host. Use the Shopify guide for a Shopify storefront. Use the Wix or Squarespace guides for those builders.',
                'If your plan cannot run custom scripts, copy the direct chat link from the workspace and add it as a normal website button.',
            ]},
            {'heading': 'What you need from V7', 'paragraphs': [
                'Open Website widget or Implementation in the console. Save the exact live address, including https and www if customers use that form. Copy the floating script, embedded panel or direct chat link.',
                'Optional one-time assistance can help with setup. It does not include installing the widget on your website.',
            ]},
        ],
        'steps': [
            {'title': 'Approve the website', 'description': 'Save the live address in the V7 workspace.'},
            {'title': 'Follow your builder guide', 'description': 'Paste the snippet using WordPress, Shopify, Wix or Squarespace.'},
            {'title': 'Test a live conversation', 'description': 'Publish, send a message and confirm it appears in Conversations.'},
        ],
        'caution': 'These guides describe the current V7 embed. Website-builder menus can change; if a menu name differs, use the builder’s site-wide custom-code or footer setting.',
    },
    '/guides/install-wordpress': _install_guide(
        'WordPress',
        'Install V7 Website Chat on WordPress | Vertex Seven',
        'Add V7 AI website chat to WordPress in minutes: approve your live domain, paste the snippet in your footer code tool or use the direct chat link.',
        [
            'Open the WordPress dashboard for the live site. Use the site-wide header or footer code tool, or add the script once in the theme footer.',
            'WordPress.com needs a plugin-enabled plan for JavaScript. If the plan strips the code, use the direct chat link instead.',
            'Publish, then open the live site and send a test message.',
        ],
        'If you cannot add scripts, copy the direct chat link from the workspace and add it as a normal button.',
    ),
    '/guides/install-shopify': _install_guide(
        'Shopify',
        'Install V7 Website Chat on Shopify | Vertex Seven',
        'Add V7 AI website chat to your Shopify storefront: approve your store domain, back up your theme, paste the snippet before </body> and test live.',
        [
            'In Shopify admin, open Online Store, then Themes. Duplicate the current theme before editing code.',
            'Open Edit code, then layout/theme.liquid. Paste the floating script once, just before the closing body tag, and save.',
            'Preview, publish, and test the storefront. Checkout pages do not use this theme file.',
        ],
        'Duplicate the theme first so you can restore the previous version if needed.',
    ),
    '/guides/install-wix': _install_guide(
        'Wix',
        'Install V7 Website Chat on Wix Sites | Vertex Seven',
        'Add V7 AI website chat to your Wix site: approve your live Wix domain, paste the floating script in Custom Code at Body end and test after publish.',
        [
            'In the Wix dashboard, open Settings, then Custom Code. Add the floating script to all pages at Body – end.',
            'Custom code depends on the Wix plan and site setup. If it is unavailable, add a button that opens the direct chat link.',
            'Publish and test the live site, not only the editor preview.',
        ],
        'Approve the exact published Wix domain in Website widget settings, including www if customers use it.',
    ),
    '/guides/install-squarespace': _install_guide(
        'Squarespace',
        'Install V7 Chat on Squarespace Sites | Vertex Seven',
        'Add V7 AI website chat to Squarespace: approve your published domain, paste the snippet in Footer Code Injection or link the direct chat button.',
        [
            'Open Website, Pages, Custom Code, then Code Injection. Paste the floating script in the Footer field and save.',
            'Code Injection depends on the Squarespace plan. If it is unavailable, add a button that opens the direct chat link.',
            'Open the published site outside the editor and send a test message.',
        ],
        'If Code Injection is not on your plan, use the direct chat link as a normal website button.',
    ),
})

# Illustrations use fictional enquiries and do not imply a completed integration.
RESOURCE_PAGES['/guides/business-use-cases']['sections'].extend([
    {'heading': 'Retail example: compare two products before checkout', 'paragraphs': [
        'A visitor asks, "Which jacket is waterproof and under £80?" Load current catalogue prices, waterproof ratings, sizes and a delivery policy. Test the same question with one product out of stock and with a lower budget. A useful answer states the supported differences and links to the matching product page; it does not invent stock or complete a purchase.',
        'Then ask, "Will it arrive by Friday?" Keep delivery estimates and dispatch cut-offs in a reviewed policy. If the necessary location or deadline is missing, the assistant should ask or route the question to your team. Check the actual product link, answer accuracy and processing cost in your own test conversation. This is a fictional test scenario, not a customer result.']},
    {'heading': 'Service example: qualify an enquiry without promising a booking', 'paragraphs': [
        'For a vehicle-detailing business, supply service areas, package descriptions, starting prices, exclusions and a working contact destination. Test an enquiry for a large vehicle with heavy staining. The assistant should explain the relevant package, request the details your team needs for a quote and distinguish a starting price from a confirmed quote.',
        'Ask for a specific appointment next. Unless an authorised booking integration actually confirms availability and saves the booking, the response should offer a contact or enquiry route and describe it as a request. Submit the form, find the saved lead and complete the human follow-up before launch. This example is illustrative and does not promise more sales.']}
])

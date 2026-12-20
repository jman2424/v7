# Shared business intelligence, channel-specific delivery

Every channel continues to use the tenant's configured model, current business
knowledge, bounded conversation context, grounded answer checks and usage-credit
enforcement. Channel guidance changes presentation and follow-up style; it grants
no new tools or access to private accounts.

| Channel | Delivery workflow |
| --- | --- |
| Website widget | Guided exploration, comparisons and approved navigation buttons |
| Email | Complete support enquiries in plain-text paragraphs, with necessary terms, approved links and review-first drafts |
| Phone | Natural spoken answers, one focused question at a time, complete material terms and honest team-message handoff |
| WhatsApp | Short mobile paragraphs, remembered choices and approved tappable page links |

## WhatsApp and phone sales conversations

On a recommendation request, use the customer's stated needs to explain why
one option fits. If one more fact would change the choice, ask for that detail.
An objection about price triggers a search for lower-priced, in-stock items in
the same category and unit. The model still has to check suitability against
the request. A cheaper item never becomes the customer's choice automatically.

Both channels recheck named service prices and numbered catalogue selections
against the current workspace. A spoken choice such as “the second one” needs
a matching previous shortlist. Only the internal V7 marketing workspace can
use platform plan recommendations. It checks current plan availability and
capacity, separates AI credit and provider charges, and leaves applications
and payments to the existing approved flows.

For phone discovery, a validated single question from the server's list may
continue an automatic call. Refusals, other model clarifications, personal
account requests and consequential actions retain their review gates. The
first declarative answer invites another question. Later replies keep listening
without repeating that invitation. Caller identity does not unlock prior calls.

### Timing and verification

The shared time available for model requests on a turn is 12 seconds on
WhatsApp and at most 16 seconds on phone. Queue time reduces the phone budget
when needed to leave two seconds of the existing playback window for completion.
A shorter configured provider timeout still applies. These limits cover model
requests, including corrections. They cannot guarantee network delivery time,
speech recognition speed or playback latency.

Run `python -m pytest tests/test_channel_sales.py` with the synthetic fixtures.
For a live comparison, use the existing WhatsApp draft timing and phone
playback events. Compare median and 95th percentile latency for similar turns,
separating catalogue lookups from model requests. Check the fraction of calls
sent for team review alongside latency. A fast deferral is not a successful answer.

## Defects corrected

The sales policy intentionally strips its internal grounding marker before
returning public agent metadata. Email and phone previously checked that stripped
field, so a genuinely validated model answer could be withheld as unverified.
The shared message handler now supplies a separate internal delivery signal only
when V7 validated the answer and its final text still matches the expected safe
formatting. The worker requires this signal. Raw agent flags, customer metadata,
remembered state, route names and saved-knowledge fallbacks cannot certify an
answer. Consequential intents and all existing approval gates still apply.

Email and phone also rejected every inline URL, including an exact approved URL
rendered from a complete saved policy or FAQ. Validated answers now reuse the
widget's approved-link canonicalizer. Email restores the current approved URL
as a labelled link; phone uses the page label in speech. Unknown, disabled or
mixed unapproved links still block delivery, as do all links in unvalidated
answers. No model URL becomes an approved destination through this repair.

WhatsApp sends a message body rather than a widget action tray. Valid navigation
IDs could therefore disappear at delivery. Its finalization now resolves those
IDs against the current tenant's enabled public destinations and appends at most
three links in selection order. Unknown/disabled IDs are ignored; model-written
URLs are never adopted as approved destinations. Existing URLs are not duplicated.
Links are appended only when the body plus the mandatory AI notice fits Twilio's
[1,600-character messaging limit](https://www.twilio.com/docs/api/errors/21617).
Verified answers are never truncated to fit a link. Already oversized answers
are left unchanged; this change does not introduce multi-message sends.

Delivery profiles are fixed server-owned guidance in the shared system prompt,
including correction attempts. They do not add a model call or select a different
model. Prices, policies, qualifications, source validation and action permissions
remain shared with the widget.

## Verification and limits

Synthetic provider tests run through the actual shared handler, sales policy,
memory, validation, worker and phone poll response. They cover the same model and
business evidence across all four channels, follow-up context, real routine-email
approval, spoken phone output, WhatsApp navigation, unsupported prices, modified
answers and forged validation flags. Existing broader regressions cover memory,
business-specific sales flows, permissions, tenant isolation and accounting.

Local checks: 190 delivery/channel/security tests passed; 626 reasoning, memory, grounding
and permission tests passed, with one environment-specific test skipped. Repository
Ruff, Python compilation and strict typing of the new channel helper passed.
These establish wiring and deterministic safeguards, not a measured improvement
in live model accuracy. No paid model requests, real email sends or calls were run.

Conversation context stays within its existing channel/session boundary. Email
uses the validated enquiry supplied at intake; unrelated emails and identities
are not joined into an inferred customer profile. Review mode remains review
mode. Phone still needs its approved provider/number setup before activation.

## Email replies, phone delivery and campaigns

Inbound email and phone use the same tenant handler as the widget and WhatsApp.
Delivery turns its verified answer into labelled links in email or concise speech
with approved page names on the phone. Email accepts a new question in the subject
and removes quoted replies and hidden HTML from the current enquiry. Automatic
email replies require a provider-authenticated sender domain and an eligible
answer. Connected Inbox replies require review. Changing email to review mode
returns automatically approved drafts to the review queue before submission.

Live calls have a separate processing lane and a 22-second answer window. A late
or unverified answer goes to the team's queue. Callers can press 0 to reach the
team (a transfer to the saved hand-over number, otherwise a message) and press 9
to end the call. The phone provider and number must be
configured before a live test.

In **Channels → Email → Email campaigns**, a business owner can draft copy using
the same public business facts and metered model, edit the subject and message,
confirm marketing consent, review the recipient count, and explicitly submit a
broadcast. The provider inserts the unsubscribe link and handles opted-out
contacts. V7 adds the sender's business mailing address and AI-assisted notice.
Submission status means provider acceptance. An uncertain outcome requires
reconciliation before further action.

The operator connects campaigns with the server-only
`V7_EMAIL_CAMPAIGN_ROUTES_JSON` mapping. Each exact tenant key needs its own
`segment_id`, verified `sender`, `business_name`, `mailing_address`, and dedicated
`api_key`. Maintain an opted-in marketing segment in Resend and keep support
enquiries outside that audience. Review expires after 30 minutes and must be
repeated if the sender configuration or audience changes. A segment can contain
up to 100 contacts, and a business can store up to 50 campaigns.

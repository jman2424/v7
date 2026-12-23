# AI identification and inbound call handling

The delivery layer identifies V7 as an AI service independently of tenant names,
greetings, model instructions and edited drafts. This is a transparency feature,
not a certification of compliance with every jurisdiction's requirements.

- Website chat identifies the assistant and explains possible errors by
  the composer, and disclosure metadata in JSON and the final SSE event.
- Console test conversations identify AI replies; appearance previews explicitly
  identify their illustrative conversation.
- WhatsApp replies carry an AI label, including voice-input error responses and
  cached Twilio retries. Existing inbound deduplication and tenant routing remain.
- Email delivery appends a fixed AI-assisted notice after the approved text.
  Operators see this rule in the hub before approving a send. Recipient binding,
  sender verification, approvals and send idempotency are unchanged. Transactional
  sign-in, password and billing templates are not AI-generated and are unaffected.
- Calls play AI and synthetic-voice identification before starting Gather. Fixed
  prompts use the configured English, French, Spanish or German call language.

Calls accept speech or a single DTMF digit. Pressing 0 passes the call to the business's hand-over number when one is saved (it rings for 20 seconds, a connected call is capped at 15 minutes, and a missed transfer falls back to a message). Without a hand-over number, pressing 0 collects a team message
and does not promise a callback. The signed
continuation fixes that turn to review mode, including if an operator later
switches the business to automatic mode. Review messages never invoke the model.
One retry is allowed after silence; repeated silence ends without creating a
fictional enquiry. Automatic calls still speak only validated, completed replies.
Polls bind the job to its stored call and turn; model timeouts keep the existing
bounded team-review fallback. No audio recordings or outbound calls are added.

The Business hub displays the incoming-call webhook and connection steps. A
voice-capable Twilio number, protected provider credentials, exact tenant route,
operator grant, business enablement and privacy confirmation are still required.
No number is purchased and no live phone route is enabled by this code change.

Verification uses synthetic provider signatures, fake delivery and isolated
storage: notice order and languages, silence retries, DTMF review, intake-mode
preservation, conflicting input rejection, call/turn isolation, email envelope
and idempotency, WhatsApp deduplication, custom branding and JSON/SSE disclosure.
Real email and telephone delivery require separately authorised live tests.

## Voice and reply timing

Phone settings offer two voices. `natural` (the default) uses Amazon Polly
generative voices through Twilio where the call language has one, and falls back
to the standard voice where it does not. Twilio lists generative voices as a
public beta and charges more for them. `standard` keeps the earlier voices.
The dashboard test reads replies with the browser's own voice, so only a real
call plays the selected voice.

The call webhook waits up to five seconds for the queued reply before asking
Twilio to poll again. At most half of the web threads may wait at once; further
calls use the earlier pause-and-poll behaviour. The microphone is allowed on the
Channels overview, Website and Phone views, for the console's own origin only.

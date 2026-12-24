# Meta direct-messaging pilot

This is backend-only and disabled by default. Use Vertex Seven-owned Meta assets
and testers. Do not connect a client or start public traffic from this pilot.

Configure separate Instagram Login and Messenger webhook subscriptions for
messages only. The app secret for each must match the Meta app that signs its
webhook. Never put real tokens in the repository or share them in chat.

- Instagram Login (professional account): callback /webhook/meta/social/instagram,
  object instagram, use its professional account ID and Instagram user token
  with instagram_business_manage_messages.
- Facebook Messenger: callback /webhook/meta/social/messenger, object page,
  use the Page ID and Page access token with pages_messaging.

For each channel prefix V7_INSTAGRAM_PILOT_ or V7_MESSENGER_PILOT_ set
TENANT to the existing V7 tenant key, ACCOUNT_ID to the sending account ID,
TESTERS to comma-separated channel-scoped sender IDs (no spaces), APP_SECRET,
VERIFY_TOKEN, ACCESS_TOKEN and GRAPH_VERSION to the approved version (vXX.0).
After configuring the explicit tester allowlist, set ENABLED=1 for that channel.
Use verified platform app roles and manual test messages. The pilot ignores
unauthorized senders, stale events, echoes and non-text messages. To stop the
pilot, remove ENABLED or set it to 0 and redeploy the configuration.

This does not implement client onboarding, history import, a shared inbox, or
human-takeover state. It is not ready for general customer traffic.

For callback verification only, configure APP_SECRET, VERIFY_TOKEN and ENABLED=1,
and leave TESTERS unset. Signed events are acknowledged but no replies are sent.

Obtain a test sender ID from a test-role account?s own inbound conversation, not
from public DMs. In the matching Meta account?s Conversations API request only
participants for the known test conversation; use the sender?s Instagram- or
Page-scoped ID, not their username or profile ID. Use the expected account token
and do not copy it into chat. Keep unrelated conversation data out of logs.

This pilot replies synchronously. Meta can retry a slow callback; the persisted
lease prevents replaying a sent or ambiguous reply. A send timeout, malformed
acknowledgment, or provider rejection is treated as uncertain and not resent.
Add a durable async inbox with fast acknowledgment before any client rollout.

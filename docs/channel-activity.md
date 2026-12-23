# Channel activity

Open Sales & Customers → Conversations → Channel activity. Selecting Phone expands the panel. Owner/operator access requires both customer and integration read permissions. Change the Channel filter above the panel, choose a UTC day and milestone, then refresh. Results show the newest 100 matching traces, including earlier milestones for context. No diagnostics export is exposed.

- Phone uses Twilio signed callbacks. Each submitted turn has its own trace. A saved draft or completed job cannot prove playback. Playback requested means V7 prepared TwiML for a verified answer. The duration here runs from job creation to response preparation and includes polling. Processing measures the queue wait. The worker outcome includes validation and any provider fetch. Neither measures speech recognition or audio transport. Older held turns appear from operation state alone.
- Support email uses signed Resend events, stored operations, separate approval and sending leases, and provider idempotency keys. The Inbox path uses the original thread when safe. The direct path uses validated message references. A team receipt can coexist with a pending review. Check the operation before acting. Marketing campaigns have separate approvals and are outside this inbox.
- WhatsApp uses the configured Meta account for V7. Other workspaces can use Twilio. A recognized sample fixture is never sent to a customer. Unmatched fixtures are only visible in server diagnostics. An arbitrary authenticated inbound payload cannot prove a human sent it. Delivery requires a signed status correlated with an accepted outbound ID in the same workspace. Meta statuses arrive on the inbound webhook. Twilio statuses arrive on `/whatsapp/status` and are recorded on the same receipt store. Unknown or early receipts cannot prove delivery.
- Web covers script requests, origin and session checks, chat and handoff. A script request alone cannot establish a successful install. There is no client playback or read receipt.
- Invalid signatures and unassigned routes cannot safely identify a workspace. Consult server rejection logs and the provider. Do not infer a provider outage from absent records.

Steps in one batch share a timestamp. Only measured intervals have milliseconds. Diagnostic writes are best effort and deduplicated by trace and milestone. UUIDs and provider addresses stay outside the timeline. The account tag is an opaque per-workspace fingerprint. The 14-day read window is enforced on every query. Writes and the channel maintenance task delete expired rows. Include inactive tenants in periodic database maintenance to physically purge dormant rows.

## Release and rollback

Run the existing migration pipeline for 20261214090000_channel_activity.sql before releasing the backend and rebuilding the console. The additive private table uses forced tenant RLS. No new secrets are required. Verify current provider event subscriptions separately. Keep delivery unknown without signed receipts.

Rollback the application first, retaining the table. After all new workers have drained and the retention period has passed, a database administrator can drop only v7_private.channel_activity. Existing operations and inbox records are independent. Do not replay accepted sends.

Before promotion, use an authorized test account to measure Polly.Amy-Neural disclosure duration and speech-end to first audio on routine and follow-up calls. Check review and keypad paths. Verify actual Meta inbound and reply delivery, Resend threading and receipts, and an installed widget from an approved origin. Synthetic tests exercise Flask and local storage only.

## Voice regression checks

Run the signed synthetic tests in tests/test_voice_turns.py. The latency probe times recognized HTTP input through returned TwiML. The old-path comparison immediately runs the worker with a stubbed unverified draft and follows the redirect without waiting for the provider. It does not time speech recognition, the model, polling pauses or first audio.

The privacy disclosure precedes input collection. Ordinary answers and follow-up questions are inside the next [Twilio Gather](https://www.twilio.com/docs/voice/twiml/gather). Speech and DTMF are collected during that prompt. The English disclosure requests 110% speed. English prompts and answers request 120% [Polly speaking rate](https://www.twilio.com/docs/voice/twiml/say/text-speech). The final turn ends the call. No input is collected during webhook processing or polling pauses.

On an authorized test line, check the disclosure and price intelligibility, interrupt a sentence by speaking and by pressing zero, and try a noisy line. Check for a single clarification, stale audio and incorrect handoffs. Measure from speech end to the first audible word separately from server preparation. Do not store recordings.

There is no streaming path in this release. If native prompt interruption is insufficient, gate a separately approved [ConversationRelay](https://www.twilio.com/docs/voice/twiml/connect/conversationrelay) trial behind a new V7_PHONE_RELAY_ENABLED switch, off by default. Require signed WebSocket setup bound to the active tenant and call, one cancellable generation per turn, stale-token rejection, DTMF fallback and privacy review before opting in. Keep the existing Gather path on failure.

### Assistant identity

In Channels → Website → Appearance, save **Assistant name**. Reload to check the
widget title and WhatsApp reply preview. The AI disclosure stays visible. A
missing name or the default Sales Assistant keeps the standard AI assistant
reply label. Replays retain the original label.

This changes V7 text only. For direct Meta senders, open the correct business
portfolio in WhatsApp Manager, select Phone numbers and the sender's profile,
then submit its business display name for review. For a Twilio-managed sender
follow [Twilio's business profile instructions](https://help.twilio.com/articles/360058712573-How-can-I-update-my-WhatsApp-business-logo-and-profile-information).
Provider approval is separate. A customer's saved contact name is theirs to edit.

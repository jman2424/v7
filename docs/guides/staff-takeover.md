# Staff takeover

On Business and Scale, a person can take a website or WhatsApp chat from the AI,
reply in that same chat, and hand it back.

## For owners

1. Open **Sales & Customers**, then **Messages**. To find a WhatsApp chat, choose
   **WhatsApp** above the list, search for the customer or a phrase and open the conversation.
   The list stays filtered while the open chat shows recent replies. Use
   **Jump to latest message** to catch up if you were reading earlier messages.
2. Select **Take over**. The AI goes silent at once, including for a reply it was
   already writing. **Take over all chats** does this for every website and
   WhatsApp chat, including new ones.
3. Write your reply. The customer sees that a person replied, not who.
4. Select **Hand back to AI**. If nobody replies for 30 minutes, the AI returns by itself.

Your staff cannot do this until you allow it. In **Team access**, tick **Read chats
and reply to customers** for each person.

The first person to take a chat keeps it, and others see their name. An owner can
take a chat from a colleague. When all chats are taken over, whoever replies first
keeps that chat.

WhatsApp only allows replies within 24 hours of the customer's last message.
Check the time remaining before taking over. If the window closes, leave the
chat open. When the customer messages again, the reply window reopens and the
chat updates automatically. Customers who opted out are never messaged.
Messages a person handles use no AI credit.

A website visitor sees your reply while their chat is open, or if they come back to
it within a day in the same browser tab.

## For operators

- `service/staff_takeover.py` holds the rules. `staff_takeovers` records who has a
  chat (channel `*` means every chat) and `staff_messages` keeps replies for two
  days. The lasting copy is in `events` with intent `staff_reply`.
- Apply `supabase/migrations/20261224160000_staff_takeover.sql` before offering it.
  Without the tables, chat works as before and the console says takeover is not ready.
- Claiming and replying need the plan, `conversations.read` and
  `conversations.reply`. Handing back never needs the plan.
- Every takeover, reply and release is audited without its message text.
- Replies are labelled in the widget and, on WhatsApp, in the message itself.
- WhatsApp replies leave from the number the customer wrote to, and only while that
  number still belongs to the business. Twilio uses the Messages API with
  `TWILIO_API_KEY` and `TWILIO_API_SECRET`, or `TWILIO_AUTH_TOKEN`.
- A send that a provider does not confirm is shown as unconfirmed and never retried
  automatically.

## Phone calls

On Home, an owner or platform operator with customer, conversation read and reply
permissions can select **Take over phone call** and choose a specific recent call.
Open its thread to check which caller you want. Recent activity can outlast a call.
V7 verifies the selected inbound call with Twilio before redirecting it.

- **Ring team number** uses the configured handover number. Twilio's answer
  indication can include voicemail. A request or ringing is not an answer.
- **Answer in browser** needs HTTPS, microphone permission and a server-side
  Voice SDK key. Stay on Home and use Mute or End call. Leaving can disconnect you.
  The incoming-only device registers before V7 asks Twilio to switch the call.
  Microphone and Twilio access apply only to a page loaded at Home, so opening the
  choices after moving there from another screen reloads Home once.
- The microphone opens once and stays on until the call ends. The page says how long
  the call lasted and any Twilio error code.
- A refused takeover says why and leaves the call with the AI. The log line is
  `PHONE_TAKEOVER outcome=refused reason=...`.
- Transfers replace AI playback, can incur provider charges, ring for 20 seconds
  and have a 15-minute connection limit. If nobody answers, a caller still on
  the line can leave a message. An uncertain redirect is never retried automatically.

For each supported Twilio account, configure a US1 API key in the service secret
`V7_VOICE_KEYS_JSON`. Map each account SID to an object with `sid` and `secret`.
Keep this outside source control. Without the key, number transfer works independently.
Regular staff do not gain phone access. Existing caller-initiated transfer remains available.

## The Messages inbox

- `GET /admin/api/inbox` lists website, WhatsApp, phone and email conversations, latest
  first. `GET /admin/api/inbox/<ref>` opens one. Both only read, and add no storage
  or retention.
- Website and WhatsApp messages come from `events`. Phone and email come from
  `business_operations`, so only an owner or platform operator sees them.
- A call with stages but no saved words is listed as having no transcript. Stages are
  never shown as speech, and a requested playback is never shown as heard.

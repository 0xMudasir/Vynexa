# Notifications: alerts and confirmations

Vynexa texts the business owner and the caller. The provider is picked with
`NOTIFY_PROVIDER` in `.env`: `console` (default, prints to the server log),
`twilio` (SMS) or `whatsapp` (WhatsApp Cloud API).

| When | To | Message |
|---|---|---|
| Booked | caller | `BlueFlame HVAC: your appointment is confirmed for Tue Nov 10, 2:00 PM CT, technician Mike. Ref BK-4821.` |
| Booked | owner | `New booking BK-4821: Maria Lopez, 8812 Maple Dr, ..., Furnace clicking, Tue Nov 10, 2:00 PM CT, Mike.` |
| Emergency, no slot free | owner | `🚨 EMERGENCY, no slot free: John Mitchell 214-555-0123, 4521 Oak Lane ..., Call back within 15 min.` |
| Callback requested / needs a human | owner | `Callback needed: Maria Lopez 214-555-0199, Furnace clicking.` |

Owner alerts are sent **before** Vynexa replies, so the reply only says
"our on-call technician has been alerted" when the alert really went out.
If it failed, the caller is told to phone the emergency line instead.
Each alert is sent once per call.

Every message is stored in the `notifications` table with status `sent`
(the provider accepted it), `failed` (refused, errored or not configured) or
`skipped` (no recipient, or the number isn't a valid phone number).

## Demo safety

With `DEMO_MODE=true` (the default), a message meant for the caller is
**never** sent to the number typed during a demo, since `555-0123` could be a
real person. It goes to `DEMO_RECIPIENT` instead, prefixed with
`[DEMO to 555-0123]`. Owner alerts always go to `OWNER_ALERT_TO`.
Set `DEMO_MODE=false` only for real customers.

Phone numbers are normalized to E.164 (US by default). Write non-US numbers
with the country code, e.g. `+923001234567`, not `03001234567`.

## Twilio (SMS)

1. Create a Twilio account and buy (or use the trial) phone number.
2. In `.env`:
   ```env
   NOTIFY_PROVIDER=twilio
   TWILIO_ACCOUNT_SID=AC...
   TWILIO_AUTH_TOKEN=...
   TWILIO_FROM_NUMBER=+1...      # or a Messaging Service SID (MG...)
   OWNER_ALERT_TO=+1...          # your phone
   DEMO_RECIPIENT=+1...          # the phone shown in the demo video
   ```
3. Trial accounts can only text **verified** numbers: verify your own
   number in the Twilio console first. Unverified numbers fail with Twilio
   error 21608, which shows up as `failed` with that message.
4. Before texting real US customers, the sending number needs carrier
   registration (A2P 10DLC, or toll-free verification).

## WhatsApp Cloud API

1. Create a Meta app with the WhatsApp product, and note the test
   **Phone number ID** and a **token**.
2. Add your phone as a test recipient in the Meta dashboard.
3. In `.env`:
   ```env
   NOTIFY_PROVIDER=whatsapp
   WHATSAPP_TOKEN=...
   WHATSAPP_PHONE_NUMBER_ID=...
   # WHATSAPP_API_VERSION=v23.0   (optional)
   OWNER_ALERT_TO=+923001234567
   DEMO_RECIPIENT=+923001234567
   ```
4. Free-form text only arrives within **24 hours after that phone last
   messaged the business number**. Before recording, send any message
   from your phone to the test number. Outside that window Meta may accept
   the request (status `sent`) but never deliver it.

## Check it before the demo

```bash
python scripts/send_test_notification.py           # test alert to OWNER_ALERT_TO
python scripts/send_test_notification.py --demo    # test confirmation to DEMO_RECIPIENT
```

The script prints any setup problems (missing keys, invalid numbers), then
the provider's answer. The server also logs setup problems at startup.

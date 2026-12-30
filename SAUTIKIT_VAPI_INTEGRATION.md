# Cache Sautikit and Vapi incoming-call integration

## Architecture

Sautikit posts inbound call events to Django. Django stores each call by its
unique Sautikit `sessionId`, normalizes the caller's Kenyan phone number, and
matches it to a Cache account and its relevant orders. Temporary context is
cached in Redis when configured; the database remains authoritative.

Vapi sends no Sautikit or Vapi call ID. The context endpoint returns customer
data only when exactly one unexpired inbound call is active. Zero calls return
`404 no_active_call`; multiple calls return `409 ambiguous_active_calls` with
no customer data. Do not select the newest call. Configure telephony to queue,
reject, or route additional callers elsewhere so only one inbound call can
reach this assistant.

Before returning context, Django verifies the selected Sautikit session
against Sautikit's call API, including its direction, active state, caller
number (when supplied), and configured Cache destination. Verification
mismatch fails closed with `403`; provider/configuration failure returns
`503`. The webhook URL secret and Vapi Bearer credential are separate.

The context returns only customer name, registered phone, registration and
lookup state, order references, service names, actual statuses, and available
estimated completion times. It excludes addresses, payment information, and
order item details. For a registered caller it also returns the AI wallet
balance, KES-per-minute price, and estimated time until the balance is used up
at the current call's elapsed rate.

## AI wallet and call billing

The charge is KES 5 per connected-call minute, calculated proportionally by
second and rounded to the nearest cent. The authoritative Sautikit call detail
record supplies the completed call's `duration_seconds`; this meters call
duration, not Vapi model tokens or Vapi's separate provider invoice. Usage is
settled once after call end. The active call may settle the wallet below zero;
the current call remains available even if its projected balance becomes
negative. On later calls, a zero or negative settled balance returns
`ai_service_status: "top_up_required"` and withholds order details until a
successful top-up makes the balance positive. The backend caps billable
duration at 900 seconds and the reconciliation command requests a Sautikit
hangup at the 15-minute limit.

The customer must explicitly approve the amount before Vapi invokes the voice
top-up tool. Django identifies the caller from the single verified active
Sautikit session, requires its phone to match the registered Cache account,
and does not trust a phone number supplied by the model. The number in the
STK prompt is the verified registered number. Wallet funds are credited only
after an M-Pesa success callback, callback amount/phone/receipt validation, and
a successful Daraja transaction-status query. Callback replays cannot credit
the same payment twice.

The authenticated customer balance endpoint is `GET /payments/ai-wallet/`
(Token authentication). It returns the KES balance for the Navbar.
Vapi's server-to-server top-up endpoint is
`POST /payments/ai-wallet/voice-top-up/` and requires the shared Bearer
credential. Its body is:

```json
{
  "amount": 100,
  "phone_number": "+2547XXXXXXXX",
  "customer_confirmed": true
}
```

`phone_number` is optional and, if supplied, must match the verified caller.
`customer_confirmed` must be `true`; the assistant should ask the caller to
confirm the exact amount and registered number first. The endpoint accepts
whole KES amounts from 1 to 250,000 and will not issue a second prompt while
one is still pending for this call. The HTTP response means the STK prompt was
initiated, not that the wallet was funded; tell the caller to enter their PIN
and wait for M-Pesa confirmation.

## Environment

Configure these values in the backend environment; do not commit real
credentials:

| Variable | Required | Purpose |
| --- | --- | --- |
| `SAUTIKIT_WEBHOOK_SECRET` | Yes | High-entropy secret in the Sautikit Events URL. |
| `SAUTIKIT_API_TOKEN` | Yes | Sautikit bearer key with permission to read calls. |
| `SAUTIKIT_CACHE_NUMBER` | Yes | Cache inbound number in Kenyan E.164 format, e.g. `+2547...`. |
| `VAPI_SERVER_SECRET` | Yes | Dedicated Vapi server-to-server Bearer credential. |
| `SAUTIKIT_API_BASE_URL` | No | Defaults to `https://api.sautikit.com`. |
| `CACHE_CALL_CONTEXT_TTL` | No | Context lifetime, 60–3600 seconds; defaults to `900`. |
| `VOICE_CONTEXT_REDIS_URL` | No | Redis URL for temporary state; falls back to `REDIS_URL`, then database-only mode. |
| `CACHE_AI_RATE_KES_PER_MINUTE` | No | Voice call rate; defaults to `5`. |

`SAUTIKIT_API_TOKEN` is sent only from the backend to Sautikit. Never put it in
Vapi, frontend code, or logs. Rotate a webhook secret if it has appeared in
proxy logs and redact the secret URL path from access logs.

## Sautikit configuration

Set the Cache number's Events URL to:

```text
https://api.cache.co.ke/webhooks/sautikit/events/<SAUTIKIT_WEBHOOK_SECRET>/
```

Ensure Sautikit posts the inbound start event before forwarding the call to
Vapi. Confirm the event includes `direction`, `sessionId`, `callerNumber`,
`destinationNumber` or `clientDialedNumber`, `callSessionState`, and
`isActive`. Call-ended events should set `isActive` to false or report
`Completed`/`Failed`.

Configure a one-inbound-call limit for the Cache number. If Sautikit does not
provide a concurrency setting, enforce this in upstream routing with a queue,
rejection, or voicemail fallback.

## Vapi configuration

Create a reusable Vapi Bearer Token credential containing
`VAPI_SERVER_SECRET`. Attach it to an API Request Tool configured as follows:

```json
{
  "type": "apiRequest",
  "name": "get_cache_customer_context",
  "description": "Retrieve the active inbound Cache customer and real order context. Never guess identity or order data.",
  "method": "POST",
  "url": "https://api.cache.co.ke/voice/incoming-customer-context/",
  "credentialId": "<VAPI_CUSTOM_CREDENTIAL_ID>",
  "body": {
    "type": "object",
    "properties": {},
    "additionalProperties": false
  }
}
```

Invoke the tool at the beginning of each inbound call. Vapi sends `{}` and
must not supply a guessed call/session ID.

Create a second API Request Tool for a caller-approved wallet top-up:

```json
{
  "type": "apiRequest",
  "name": "top_up_cache_ai_wallet",
  "description": "After the caller explicitly confirms the exact amount and their registered phone, request an M-Pesa STK prompt. Never call before confirmation.",
  "method": "POST",
  "url": "https://api.cache.co.ke/payments/ai-wallet/voice-top-up/",
  "credentialId": "<VAPI_CUSTOM_CREDENTIAL_ID>",
  "body": {
    "type": "object",
    "properties": {
      "amount": {"type": "number"},
      "phone_number": {"type": "string"},
      "customer_confirmed": {"type": "boolean"}
    },
    "required": ["amount", "customer_confirmed"],
    "additionalProperties": false
  }
}
```

Attach the same dedicated Bearer credential. The optional phone must be the
registered number returned by the context tool; backend verification rejects
any other number.

Add these instructions to the assistant:

> At the start of every inbound call, call `get_cache_customer_context`.
> Treat the caller as identified only when `customer_found` is true and
> `registration_status` is `registered`. Use only the returned name and order
> information. Never invent an order, status, date, or identity. If the lookup
> is pending, failed, unregistered, or the endpoint returns `no_active_call`,
> `ambiguous_active_calls`, or another error, ask the caller for their order
> reference and offer escalation. Do not disclose order information until the
> caller provides the reference and confirms the name associated with it. If
> no completion estimate is present, say it is unavailable. Check
> `estimated_seconds_until_balance_exhausted` and
> `estimated_balance_after_current_call`; if the current call is likely to
> exhaust the balance, politely tell the caller and offer an optional top-up.
> Do not interrupt the current call solely because the wallet is low.
>
> If `ai_service_status` is `top_up_required`, do not answer order or service
> questions. Explain that a wallet top-up is required and offer the top-up
> flow. The context response intentionally contains no order data in this
> state.
>
> For a top-up, state the requested KES amount and the registered phone number
> (mask all but its last three digits), then ask for explicit permission to
> send an M-Pesa prompt. Only after an unambiguous yes, call
> `top_up_cache_ai_wallet` with the exact amount, the verified registered
> phone number, and `customer_confirmed: true`. If the caller changes the
> amount, repeat the amount and obtain confirmation again. Say the prompt was
> initiated only if the tool confirms it; never say funds were added until a
> refreshed context shows the credited balance. Call context again after
> payment confirmation to get the updated balance. AI usage is charged after
> the call ends at KES 5 per connected minute, prorated by second. If a
> completed call leaves a non-positive balance, do not provide AI service on
> later calls until the caller tops up.

## Deploy and verify

1. Review the production migration state, deploy the code, then run
   `python manage.py migrate`.
2. Set the environment values above and restart the API.
3. Configure Sautikit's Events URL and one-call concurrency policy.
4. Configure Vapi's reusable Bearer credential and API Request Tool.
5. Place a controlled inbound test call. Verify the event creates one
   `IncomingCallSession`, the caller is normalized, and the authenticated Vapi
   request returns only that caller's Cache order context.
6. Confirm Vapi asks before top-up, the STK push goes only to the caller's
   registered number, and the wallet remains unchanged until the validated
   M-Pesa success callback is received.
7. Test a completed call's prorated charge, repeated end callbacks, negative
   balance, no active call, two active calls, and TTL expiry.
8. Schedule `python manage.py reconcile_ai_wallet` to run regularly (every
   minute or more often). It retries unsettled call usage and enforces the
   15-minute hangup limit. Also schedule
   `python manage.py purge_expired_call_sessions` every five minutes; it expires
   active records and temporary Redis state but preserves call history.

The API endpoint uses `POST`, requires `Authorization: Bearer
<VAPI_SERVER_SECRET>`, and sends `Cache-Control: no-store`. No production
migration, provider dashboard update, or live test call is performed by this
code change.

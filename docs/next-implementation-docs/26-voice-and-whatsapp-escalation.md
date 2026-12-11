# Phase 26: Voice calls and WhatsApp escalation

> Status: **Proposed** · Depends on: existing Phase 14 (approval engine), Phase 16 (notifications), Phase 17 (security/observability); Phase 25 recommended for approval deep links · Priority: **Later / high external dependency**

## 1. Goal

Allow the platform to contact an authorized company user when an agent is blocked by a high-priority approval or clarification. The agent should not call a customer whenever it has a small question. A central escalation policy chooses the appropriate channel using urgency, user preferences, working hours, risk and opt-in status.

Initial channels:

- In-app and mobile push notification.
- WhatsApp Business message with a secure deep link.
- Outbound phone call through a telephony provider for urgent cases.

Voice is an escalation and clarification channel; it is not a replacement for the existing approval engine.

## 2. Recommended escalation flow

```text
Agent reaches approval / blocking clarification
        |
        v
Create approval or clarification record
        |
        v
Escalation Policy Service
  ├─ risk and urgency
  ├─ assigned approver and fallback
  ├─ user channel preferences + consent
  ├─ local time / quiet hours
  └─ retry and rate limits
        |
        +--> In-app / push notification
        |
        +--> WhatsApp template message + secure deep link
        |
        +--> Voice call when policy threshold is met
                    |
                    v
             Call outcome recorded
                    |
                    v
          User reviews/approves in secure channel
```

The worker agent requests an escalation. It does not possess telephony or WhatsApp credentials and cannot bypass the policy service.

## 3. Clarification vs. approval

Treat these as different interactions:

- **Clarification:** The agent asks a question to obtain missing context. The user can respond by voice or text; the answer is recorded as task input and may trigger a new task-context build.
- **Approval:** The user authorizes a specific action. The approval engine controls the decision, role, quorum, amount thresholds and audit trail.

For the first release, do not accept a simple spoken "yes" as authorization for payments, financial postings or other high-risk operations. A call may notify the user, read a concise summary and send a secure approval link. The actual approval should occur in the authenticated app/web flow. Any future voice-based approval must have explicit step-up identity verification, transaction read-back, anti-replay controls and legal/security review.

## 4. Voice architecture

Create a provider-neutral interface:

- `VoiceProvider.create_outbound_call(...)`
- `VoiceProvider.get_call_status(...)`
- `VoiceProvider.end_call(...)`
- `VoiceProvider.handle_status_webhook(...)`

Keep telephony separate from the LLM voice conversation service:

```text
Escalation Service
      |
      v
Voice Provider Adapter (e.g. Exotel)
      |
      | PSTN call + bidirectional audio WebSocket
      v
Voice Session Gateway
  ├─ identify task/approval context
  ├─ speech-to-text
  ├─ constrained conversation/LLM
  ├─ text-to-speech
  ├─ tool: request clarification response
  └─ tool: send secure approval link
```

Exotel documents an outbound Connect Voice AI API that dials a number and streams audio over a bidirectional WebSocket to a voice bot. Treat it as a candidate adapter, not a hard-coded dependency: https://developer.exotel.com/docs/agentstream/connect-voice-ai.

The voice session must be narrowly scoped to one approval/clarification. It must not have unrestricted access to company tools or unrelated memory.

## 5. WhatsApp architecture

- Build a `WhatsAppProvider` adapter around the approved WhatsApp Business Platform/provider integration.
- Use approved templates for business-initiated notifications where required.
- Capture and retain explicit user opt-in and channel preference.
- Messages should contain a short reason and a secure link to the authenticated app/web task.
- Validate webhook signatures and deduplicate inbound/outbound events.
- Store delivery state, template/version and provider message ID.

WhatsApp Business Calling is a separate capability from WhatsApp messaging and has permission/eligibility requirements. Twilio's documentation describes advance call permission and account prerequisites for business-initiated WhatsApp calls: https://www.twilio.com/docs/voice/whatsapp-business-calling. Do not assume every account/number is enabled. Start with WhatsApp messages; evaluate calling separately after business verification and provider confirmation.

## 6. Escalation policy configuration

Company admins should configure:

- Which events may trigger WhatsApp or calls.
- Priority/severity thresholds.
- Primary and fallback approver.
- Allowed channels per user.
- Quiet hours, local timezone and holidays.
- Maximum attempts and cooldown period.
- Escalation delay between push, WhatsApp and phone call.
- Whether call recording is disabled or enabled with required disclosure/consent.
- Maximum call duration and handoff-to-human policy.

Provide safe defaults: in-app/push first; WhatsApp for overdue/high-priority events; phone call only for urgent blocked work and users who opted in. Add deduplication and per-user call/message rate limits to prevent notification storms.

## 7. Conversation design

At the beginning of the call:

- Identify the business and state that the caller is an AI assistant.
- Explain the reason for the call in one sentence.
- Confirm that the user is the intended recipient without revealing sensitive data to an unverified person.
- Offer a secure app link or transfer/decline option.
- Ask only the minimum clarification question necessary.
- Summarize the response and confirm it was recorded.

Never read bank details, full personal identifiers or unnecessary invoice/customer data aloud. Provide a way to opt out of automated calls. Follow applicable telecom, privacy, recording and messaging requirements before production rollout.

## 8. Data model additions

Inspect existing notifications, preferences, approvals and audit tables first. Add only missing records:

- `communication_preferences`: company_id, user_id, channel, enabled, consent_status, consent_source, quiet_hours, timezone.
- `communication_escalations`: company_id, task_id, approval_id nullable, recipient_user_id, reason, priority, status, created_at, resolved_at.
- `communication_attempts`: escalation_id, channel, provider, provider_reference, status, attempt_number, scheduled_at, completed_at, outcome.
- `voice_sessions`: escalation_id, provider_call_id, status, duration_seconds, transcript_reference, recording_reference nullable, consent_state, retention_until.
- `whatsapp_messages`: escalation_id, template_id, provider_message_id, delivery_status, webhook_event_id.

Apply tenant RLS, retention rules and PII redaction. Do not place raw transcripts or recordings in general application logs.

## 9. API and event flow

- `POST /tasks/{task_id}/clarifications` creates a clarification request.
- `POST /approvals/{approval_id}/escalations` requests policy evaluation.
- `GET /communications/{escalation_id}` retrieves authorized status.
- Provider webhooks update attempt/session state after signature validation.
- All outbound communication is queued through durable Temporal activities with retry and idempotency.

Provider callbacks must be authenticated, deduplicated and associated with the expected call/message ID. A webhook must not be able to approve a business operation directly.

## 10. Implementation steps

1. Extend notification preferences with channel consent, quiet hours and escalation thresholds.
2. Implement the central escalation policy service using existing approvals and notifications.
3. Add WhatsApp text notification templates and secure deep links.
4. Pilot one India telephony provider for outbound AI clarification calls.
5. Add constrained voice session gateway and call outcome tracking.
6. Add approval-link handoff; keep high-risk decisions inside authenticated approval UI.
7. Evaluate WhatsApp Business Calling only after provider/account eligibility is confirmed.
8. Add monitoring, opt-out, retention, rate limits and support runbooks.

## 11. Testing and definition of done

- An agent cannot initiate arbitrary calls/messages outside policy.
- No call occurs without valid user consent and allowed calling hours.
- Retries are rate-limited and idempotent.
- The AI identifies itself and does not disclose sensitive data before recipient verification.
- Clarification responses are attached to the correct task and source.
- Phone-call responses cannot bypass approval policy.
- WhatsApp webhooks are signature-verified and deduplicated.
- Provider failures fall back to configured channels and remain visible in activity/audit records.
- Consent revocation stops future outbound communication.

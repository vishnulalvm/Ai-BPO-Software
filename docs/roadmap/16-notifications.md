# Phase 16: Notifications

> Status: **Proposed** · Depends on: 07 · Estimated effort: 4–5 days

## 1. Goal

People learn about approvals, failures, integration problems and daily summaries in-app, by email and later WhatsApp, according to the Notifications settings already in the UI.

## 2. Requirements

**Functional**
- Events: approval requested/reminder/escalated, task failed, integration needs attention, usage limit, daily digest.
- Channels: in-app (bell + toasts), email, WhatsApp (phase 2), desktop native (Tauri, Phase 19).
- Per-user preferences per event and channel; company defaults.
- Actionable messages: approve/reject links (signed, Phase 14).

**Non-functional**
- Delivery retried; deduped; rate limited (no notification storms).
- Email deliverability: SPF, DKIM, DMARC on sending domain.
- Unsubscribe / preference link in every email.

## 3. Tech stack

| Concern | Choice |
| --- | --- |
| Email | **Resend** or **Amazon SES** (SES `ap-south-1` is cheapest at scale) |
| Templates | **React Email** (shares the design language) rendered to HTML, or Jinja2 + MJML |
| WhatsApp | **WhatsApp Business Cloud API** (Meta) directly, or via Gupshup/Twilio; requires approved message templates |
| Orchestration | Own `NotificationService` + Temporal activities; consider **Novu** (open source) if channels multiply |
| In-app | `notifications` table + SSE events |

## 4. Architecture

```
Domain event (outbox) → NotificationRouter
   → resolve recipients (roles/approvers) → load preferences
   → per channel: enqueue delivery (Temporal activity with retries)
   → record delivery status (sent, failed, read)
Digest: Temporal Schedule daily per company time zone → summarise → email
```

## 5. Implementation steps

1. `notifications`, `notification_preferences`, `notification_deliveries` tables.
2. Router mapping event types → templates → recipients.
3. In-app bell in Header, unread count, mark read; toasts for live events.
4. Email provider + templates (approval request with buttons, failure, digest); domain authentication.
5. Preferences UI (extend existing Settings → Notifications).
6. WhatsApp: business verification, template approval, opt-in capture, send activity.

## 6. Testing and definition of done

- Router unit tests (who gets what).
- Email rendering snapshot tests; sandbox sending.
- E2E: approval request → bell shows it → email arrives in test inbox (Mailpit locally, `brew install mailpit`).

## 7. Dependencies and prerequisites

- Phase 07 SSE; Phase 14 signed action links; verified sending domain.

## 8. Scalability and extensions

- Mobile push (FCM/APNs) when a mobile app exists.
- Slack / Microsoft Teams channels.
- Smart batching ("5 approvals waiting") to reduce noise.

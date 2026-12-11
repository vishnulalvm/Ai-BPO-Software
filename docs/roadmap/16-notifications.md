# Phase 16: Notifications

> Status: **Done** (11 December 2026) · Depends on: 07 · Estimated effort: 4–5 days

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

### Decision changes (made while building)

The owner decided three things when the phase began (11 December 2026): **an email's button opens the request in Opsdesk** and nothing is decided from the email itself, **WhatsApp is left for later**, and **email goes out over plain SMTP**, so no provider is fixed yet.

| Planned | Built | Why |
| --- | --- | --- |
| Approve and reject links in the email, signed (Phase 14) | The email has one button, "Open in Opsdesk". The person signs in and decides there | The owner's decision. A request guards a payment or an entry in the books: whoever holds a forwarded email must not be able to decide it, and mail scanners open every link |
| WhatsApp through the Business Cloud API | Not built | The owner's decision. It needs Meta's business verification and approved templates, which do not exist |
| Resend or Amazon SES | SMTP (`OPSDESK_SMTP_HOST` and the settings beside it), which SES, Resend and a test inbox all speak | The owner's decision. The provider is chosen at deployment by setting a host and a password |
| A router that reads domain events from the outbox | `Notifier` (`modules/notifications/service.py`) writes what people are told in the transaction of the action itself; `routing.py`, which is pure, decides who and how | An action and what is said about it are saved together or not at all. No consumer to keep running, no position to remember, and nothing is said about an action that was rolled back |
| One Temporal activity per delivery | An email that is owed is a row in `notification_deliveries`. The worker's `Postman` sends what is due every 10 seconds and tries a failed one again after 1, 5 and 15 minutes, 1 and 3 hours | "Several things for one person go out as one email" needs a look at everything that person is owed, which rows give and a workflow per email does not. The worker's loop already does such jobs (new mail, old files) |
| A Temporal Schedule per company for the daily digest | The worker looks every 5 minutes for companies whose hour has come (`Digests`); a `notification_digests` row per company and day makes it once | No schedule to create, move with the company's time zone or delete with the company |
| React Email, or Jinja2 with MJML | Python functions that return the text and the HTML of an email (`letters.py`) | Three plain emails. No Node build inside the API and no new dependency; the tests read the text as a person would |
| Preferences per event and channel | Per kind of news and channel: approval requests (asked, reminded, passed up, second person), failed tasks, integration alerts, usage, daily summary | A person who wants requests wants the reminder too. Five rows fit on a phone; eight events times two channels do not |
| An unsubscribe link in every email | Every email ends with a link to the person's notification settings, and carries it as `List-Unsubscribe` | The settings need a sign-in, so it is not the one-click unsubscribe that bulk senders must offer. These are emails about the person's own work, to members only |
| Mailpit as the test inbox | A mail server of the tests' own (`apps/api/tests/mailbox.py`), which Playwright also starts as a program | Nothing to install, locally or in CI. Mailpit still works for looking at emails by hand: set `OPSDESK_SMTP_HOST=localhost`, port 1025, security `none` |
| (not planned) | A workflow's notification step tells the people it names, in Opsdesk and by email | It said "Not run" since Phase 08, and "Report back" is the last step of every standard workflow |
| Invitation emails from Opsdesk (carried from Phase 04) | Still sent by Clerk | Only Clerk can make the sign-up link an invitation needs |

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

## 9. Outcome (as delivered)

### What exists

- **Who is told of what.** Decided on the server, when the thing happens:

  | What happened | Who is told |
  | --- | --- |
  | An agent asks for approval | Everyone who may decide the request: its approver's role and the roles above |
  | A request still waits (an approval step's "Remind after 4 hours") | The same people |
  | A request was passed up (after 1 day) | The people who may decide it now |
  | A request that needs two got its first yes | The others who may decide; not the person who answered |
  | A task failed | Whoever started it, and the managers, admins and owners |
  | A connection needs attention, or an agent cannot watch its inbox or sheet | Admins and owners, once a day for each connection |
  | 80% and 100% of the month's actions are used | Admins and owners |
  | A workflow's notification step | The people the step names |

- **The bell** in the header: how many the person has not read, and the list, the newest first, 30 at a time. A line opens what it is about: the task in its drawer (also one that finished long ago and is not on the board), or the Integrations or the Usage page. "Mark all as read" marks them all. What is new while the page is open also shows as a toast, once.
- **Settled news is read.** When a request is decided, expires or its task is cancelled, what was said about it is marked as read for everyone and the emails about it that still wait are not sent. The same for a failed task that someone retries or cancels.
- **Each person's own choices** (Settings → Notifications): for each kind of news their role can get, a switch for Opsdesk and one for email. A viewer is offered the daily summary only, an operator also failed tasks, a manager also approval requests, admins and owners everything. Until a person chooses, they are told everything in Opsdesk, and by email what the company's switches say. Those switches are the old four, plus "Usage", and only admins and owners see them.
- **Email** over SMTP, sent by the worker. One email per person: what happens within 5 minutes of the last email to them goes out together, up to 10 things listed, under one subject ("3 things in Opsdesk need a look at Northstar"). An email about one thing has that thing as its subject and one button. A mail server that is busy is tried again five times over about four hours; an address it refuses for good is not tried again. Nothing is sent about what the person has read in Opsdesk meanwhile, what is settled, what is older than a day, or to someone who left the company. Each row keeps what became of it and why.
- **The daily summary**: from 18:00 by the company's own clock, an email to everyone who gets it, with the tasks finished and failed that day, the requests that wait, and the connections that need attention, each task with a link. No email on a day when nothing happened. Once a day for each company, however many workers run.
- **A link from an email** names the company and the task (`#/board?company=…&task=…`). The web app switches to that company, opens the task, and takes both out of the address. A link to a company the person is not in says so.
- **A notification step** tells "Whoever started the task" (the choice a new step has), "Managers, admins and owners", "Admins and owners", "Owners" or "Everyone in the company". "Email" also emails them. A step saved before there were choices, with a job title, a name or an address typed in, tells the people it matches, or whoever started the task. The step's line says who was told and how. "WhatsApp" says "Not run".
- **A task remembers who started it** (`tasks.created_by_id`), in the workspace or through an agent in chat.
- **API:** `GET /notifications` (the person's own, in pages, with the unread count), `POST /notifications/read` (some or all), `GET` and `PUT /notifications/preferences`. Events `notification.created` and `notification.read` go to that person's windows only.
- **Tables** (migration `0017`): `notifications`, `notification_preferences`, `notification_deliveries`, `notification_digests`, each with row-level security. Two functions let the worker find what is due across companies without reading the rows themselves.
- **Settings for the server** (`apps/api/.env.example`): `OPSDESK_SMTP_HOST`, port, username, password, security (STARTTLS, TLS, or none outside staging and production), `OPSDESK_MAIL_FROM`, how often the worker sends, the gap between two emails to one person, and the summary's hour. Without a host nothing is sent: the settings screen says "Opsdesk cannot send email yet", and a step that says "Email" says that no email was sent.
- **Tests:** 1,151 pytest tests of the API (98% coverage), 62 of the connector, 331 Vitest tests, 27 Playwright tests. `just ci` passes locally. `tests/test_notifications.py` covers who is told, the words of every email, the SMTP client against a mail server on the same computer, each rule of the postman, the summary across a time zone, the choices by role, and that nobody reads or marks another person's notifications. The end-to-end test lets an agent ask for approval, finds the request under the bell and in the test inbox, follows the email's link into the task, approves there and sees the line read.

### What changed for people who used the app before

- **Settings → Notifications is each person's own.** It was four switches for the whole company that did nothing, under the words "No email is sent yet". The four are now the company's defaults for email, below the person's own choices. "Daily digest" is called "Daily summary".
- **"Report back" tells someone.** The last step of every standard workflow said "Not run: notifications cannot be sent yet". It now tells whoever started the task and says "Told Asha in Opsdesk". A new agent's first workflow reports to whoever started the task; it named "Operations manager" before.
- **The builder's "Notify" field is a list of choices.** What was typed there before is kept and still shown.
- **Tasks added before this phase have no starter.** Their report tells nobody, and their failure goes to the managers, admins and owners.

### Not verified

- **A real mail server.** No SMTP account exists. The client was tried against a mail server of the tests' own, which speaks plain SMTP: the STARTTLS, TLS and password paths have run against nothing. Amazon SES, Resend and the others have their own limits and answers.
- **Whether the emails arrive and how they look.** No sending domain, so no SPF, DKIM or DMARC. The HTML was looked at in Chromium at two widths, not in Gmail, Outlook or a phone's mail app.
- **An email's link through a real sign-in.** With Clerk, a person who is signed out is sent to sign in first. Whether they land on the task afterwards has not been tried (Phase 04's keys).
- **A day's turn and load.** The summary's hour is tested with dates, not watched on a running system. Sending was tried with a handful of people, one email after the other.

### Known limits

- **No WhatsApp, no push, no desktop notifications.** A person who is not looking at Opsdesk learns by email, or not at all when email is off.
- **Nothing is decided from an email.** The link opens the request; the person signs in and decides there.
- **No bounce or complaint handling.** An address that bounces after the mail server took the email is emailed again next time. No one-click unsubscribe.
- **An email can go out twice** when the worker stops between handing it to the mail server and noting that it did.
- **The gap between emails is the server's** (5 minutes), not the person's. No quiet hours, no "only urgent".
- **A quiet office computer tells nobody.** Its integrations read "needs attention" on the Integrations screen, as before. Offices switch the computer off at night, and a notification every morning would be noise.
- **A connection that keeps failing is told once a day**, to admins and owners only, not to whoever's task met it. The failed task tells them.
- **A kind of news switched off in Opsdesk is not kept at all:** it is not under the bell later.
- **The bell is the open company's.** A person in two companies sees the other's when they switch; an email names its company.
- **Notifications are kept for good.** No retention rule yet.
- **Choices and read marks are not in the audit log.** They are a person's own and change nothing in the company.
- **English only**, and the summary counts by the company's time zone, not the person's.
- **Invitation emails still come from Clerk** and do not name the company or the inviter.

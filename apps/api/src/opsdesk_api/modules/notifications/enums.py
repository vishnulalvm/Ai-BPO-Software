from enum import StrEnum


class NotificationKind(StrEnum):
    """What a person is told about."""

    APPROVAL_REQUESTED = "approval_requested"  # an agent stopped and a request waits
    APPROVAL_REMINDER = "approval_reminder"  # it still waits
    APPROVAL_ESCALATED = "approval_escalated"  # nobody answered and it went one level up
    APPROVAL_SECOND = "approval_second"  # one person approved and a second must
    TASK_FAILED = "task_failed"
    INTEGRATION_ATTENTION = "integration_attention"  # a connection stopped working
    USAGE = "usage"  # a share of the month's actions is used
    STEP = "step"  # a notification step of a workflow


class Group(StrEnum):
    """What a person chooses about: the rows of Settings → Notifications. The company's own switches
    (``CompanySettings.notifications``) have the same names."""

    APPROVALS = "approvals"
    FAILURES = "failures"
    INTEGRATION_ALERTS = "integration_alerts"
    USAGE = "usage"
    DAILY_DIGEST = "daily_digest"


class Channel(StrEnum):
    APP = "app"  # the bell in Opsdesk
    EMAIL = "email"


class DeliveryKind(StrEnum):
    NOTIFICATION = "notification"  # the email about one notification
    DIGEST = "digest"  # the day's summary


class DeliveryStatus(StrEnum):
    WAITING = "waiting"  # not sent yet, or to be tried again
    SENT = "sent"
    FAILED = "failed"  # given up after the last try
    DROPPED = "dropped"  # never sent, and why is in ``problem``: read first, settled, or no email on this server

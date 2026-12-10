"""Approval rules that say what they are about and who decides, each person's decision, the parties agents
have dealt with, and the audit log (Phase 14).

The audit log is written by the application and sealed by the database. The application's role may insert
and read, nothing else. A deferred trigger numbers each entry when its transaction commits and chains it to
the entry before: ``hash`` is the SHA-256 of the previous hash and the entry's own content. One company's
commits take their numbers one after the other (an advisory lock, held for the moment of the commit only).
``audit_check`` goes through a company's chain and says where it breaks.

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-09 19:00:00
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0015"
down_revision: str | Sequence[str] | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "opsdesk_app"
NEW_TABLES = ("audit_log", "counterparties", "approval_decisions")
PARTIES = sa.Enum(
    "any", "new", "listed", "unlisted", name="parties", native_enum=False, create_constraint=True, length=32
)
APPROVER = sa.Enum("manager", "admin", "owner", name="approver", native_enum=False, create_constraint=True, length=32)
KIND = sa.Enum(
    "posting",
    "payment",
    "email",
    "sheet",
    "file",
    "other",
    name="kind",
    native_enum=False,
    create_constraint=True,
    length=32,
)
# The rules a company starts with, as they are on the day of this migration:
# (key, label, detail, kinds of action, enabled, amount in paise, which parties).
RULES = (
    (
        "amount",
        "Entries and payments above an amount",
        "An entry in the books or a payment above this amount waits for a person.",
        ["posting", "payment"],
        True,
        10_000_000,
        "any",
    ),
    (
        "new-vendor",
        "First time with a vendor or customer",
        "An entry or payment for a party that Opsdesk has done nothing with before.",
        ["posting", "payment"],
        True,
        None,
        "new",
    ),
    (
        "external-email",
        "Emails that are sent",
        "The agent writes the email. A person reads it before it goes out.",
        ["email"],
        True,
        None,
        "any",
    ),
    (
        "sheet",
        "Changes to a spreadsheet",
        "Rows an agent adds and cells it changes in Google Sheets or Excel.",
        ["sheet"],
        False,
        None,
        "any",
    ),
)


def upgrade() -> None:
    op.create_table(
        "audit_log",
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("seq", sa.BigInteger(), nullable=True),
        sa.Column("prev_hash", sa.Text(), nullable=True),
        sa.Column("hash", sa.Text(), nullable=True),
        sa.Column("actor_kind", sa.String(length=16), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("actor_name", sa.Text(), nullable=False),
        sa.Column("actor_email", sa.Text(), nullable=True),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("entity_id", sa.Uuid(), nullable=True),
        sa.Column("task_id", sa.Uuid(), nullable=True),
        sa.Column("agent_id", sa.Uuid(), nullable=True),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("outcome", sa.String(length=16), nullable=False),
        sa.Column("data", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("ip", sa.Text(), nullable=True),
        sa.Column("user_agent", sa.Text(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id"], ["companies.id"], name=op.f("fk_audit_log_company_id_companies"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_log")),
        sa.UniqueConstraint("company_id", "seq", name=op.f("uq_audit_log_company_id_seq")),
    )
    op.create_index("ix_audit_log_company_id_at", "audit_log", ["company_id", "at"], unique=False)
    op.create_table(
        "counterparties",
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id"], ["companies.id"], name=op.f("fk_counterparties_company_id_companies"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_counterparties")),
        sa.UniqueConstraint("company_id", "key", name=op.f("uq_counterparties_company_id_key")),
    )
    op.create_table(
        "approval_decisions",
        sa.Column("approval_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("approved", sa.Boolean(), nullable=False),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["approval_id"],
            ["approvals.id"],
            name=op.f("fk_approval_decisions_approval_id_approvals"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["companies.id"],
            name=op.f("fk_approval_decisions_company_id_companies"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_approval_decisions_user_id_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_approval_decisions")),
        sa.UniqueConstraint("approval_id", "user_id", name=op.f("uq_approval_decisions_approval_id_user_id")),
    )
    op.create_index(op.f("ix_approval_decisions_approval_id"), "approval_decisions", ["approval_id"], unique=False)

    op.add_column(
        "approval_rules",
        sa.Column("actions", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
    )
    op.add_column("approval_rules", sa.Column("parties", PARTIES, server_default="any", nullable=False))
    op.add_column(
        "approval_rules",
        sa.Column("party_names", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
    )
    op.add_column("approval_rules", sa.Column("approver", APPROVER, server_default="manager", nullable=False))
    op.add_column(
        "approval_rules", sa.Column("approvals_needed", sa.SmallInteger(), server_default="1", nullable=False)
    )
    op.create_check_constraint(
        op.f("ck_approval_rules_approvals_needed_one_or_two"), "approval_rules", "approvals_needed IN (1, 2)"
    )
    # Never used: rules are typed conditions, each of which can say in a sentence why it matched.
    op.drop_column("approval_rules", "expression")

    op.add_column(
        "approvals", sa.Column("reasons", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False)
    )
    op.add_column("approvals", sa.Column("kind", KIND, nullable=True))
    op.add_column("approvals", sa.Column("counterparty", sa.Text(), nullable=True))
    op.add_column("approvals", sa.Column("approver", APPROVER, server_default="manager", nullable=False))
    op.add_column("approvals", sa.Column("needed", sa.SmallInteger(), server_default="1", nullable=False))
    op.add_column("approvals", sa.Column("escalated_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(op.f("ck_approvals_needed_one_or_two"), "approvals", "needed IN (1, 2)")
    op.execute("UPDATE approvals SET reasons = jsonb_build_array(reason)")
    # Requests that were decided before this: the one person who decided is their one decision.
    op.execute(
        """
        INSERT INTO approval_decisions (id, company_id, approval_id, user_id, name, approved, comment, decided_at)
        SELECT gen_random_uuid(), a.company_id, a.id, a.decided_by, coalesce(nullif(u.name, ''), u.email),
               a.status = 'approved', a.comment, a.decided_at
        FROM approvals AS a JOIN users AS u ON u.id = a.decided_by
        WHERE a.status <> 'pending'
        """
    )

    for table in NEW_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"""
            CREATE POLICY tenant_isolation ON {table}
            USING (company_id = (SELECT app_company_id()))
            WITH CHECK (company_id = (SELECT app_company_id()))
            """
        )
    op.execute(f"REVOKE UPDATE, DELETE ON audit_log FROM {APP_ROLE}")

    # What an entry's hash covers: everything a person wrote or saw, in an order and a form that do not change.
    op.execute(
        """
        CREATE FUNCTION audit_entry_text(e audit_log) RETURNS text
        LANGUAGE sql IMMUTABLE
        AS $$
            SELECT jsonb_build_array(
                e.id::text, e.company_id::text, floor(extract(epoch FROM e.at) * 1000000)::bigint,
                e.actor_kind, e.actor_id::text, e.actor_name, e.actor_email, e.action, e.entity_id::text,
                e.task_id::text, e.agent_id::text, e.summary, e.outcome, e.data, e.ip, e.user_agent
            )::text
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION audit_seal() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public
        AS $$
        DECLARE
            entry audit_log;
            last_seq bigint;
            last_hash text;
        BEGIN
            -- One company's commits take their numbers one after the other.
            PERFORM pg_advisory_xact_lock(hashtextextended('audit:' || NEW.company_id::text, 0));
            SELECT * INTO entry FROM audit_log WHERE id = NEW.id;
            IF entry.id IS NULL OR entry.seq IS NOT NULL THEN
                RETURN NULL;
            END IF;
            SELECT seq, hash INTO last_seq, last_hash
            FROM audit_log
            WHERE company_id = NEW.company_id AND seq IS NOT NULL
            ORDER BY seq DESC
            LIMIT 1;
            UPDATE audit_log
            SET seq = coalesce(last_seq, 0) + 1,
                prev_hash = coalesce(last_hash, ''),
                hash = encode(sha256(convert_to(coalesce(last_hash, '') || audit_entry_text(entry), 'UTF8')), 'hex')
            WHERE id = NEW.id;
            RETURN NULL;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE CONSTRAINT TRIGGER audit_seal AFTER INSERT ON audit_log
        DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW EXECUTE FUNCTION audit_seal()
        """
    )
    # Goes through one company's chain. ``broken_at`` is the number of the first entry that does not fit:
    # it was changed, or the entry before it is missing. NULL: the chain holds. Run as the caller, so the
    # application's role checks its own company only.
    op.execute(
        """
        CREATE FUNCTION audit_check(company uuid) RETURNS TABLE (entries bigint, broken_at bigint)
        LANGUAGE plpgsql STABLE
        AS $$
        DECLARE
            e audit_log;
            expected bigint := 1;
            previous text := '';
        BEGIN
            FOR e IN SELECT * FROM audit_log WHERE company_id = company AND seq IS NOT NULL ORDER BY seq LOOP
                IF e.seq <> expected
                    OR e.prev_hash IS DISTINCT FROM previous
                    OR e.hash IS DISTINCT FROM
                        encode(sha256(convert_to(previous || audit_entry_text(e), 'UTF8')), 'hex')
                THEN
                    entries := expected - 1;
                    broken_at := expected;
                    RETURN NEXT;
                    RETURN;
                END IF;
                expected := expected + 1;
                previous := e.hash;
            END LOOP;
            entries := expected - 1;
            broken_at := NULL;
            RETURN NEXT;
        END
        $$
        """
    )
    for signature in ("audit_entry_text(audit_log)", "audit_check(uuid)"):
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO {APP_ROLE}")
    op.execute("REVOKE ALL ON FUNCTION audit_seal() FROM PUBLIC")

    # The rules that existed were labels. Each known one now says what it is about. "Leave and attendance
    # changes" named nothing an agent can do: it becomes the rule about spreadsheets, where such changes
    # are made.
    op.execute("UPDATE approval_rules SET key = 'sheet' WHERE key = 'hr'")
    for position, (key, label, detail, actions, enabled, threshold, parties) in enumerate(RULES):
        row = {
            "key": key,
            "label": label,
            "detail": detail,
            "actions": json.dumps(actions),
            "enabled": enabled,
            "threshold": threshold,
            "parties": parties,
            "position": position,
        }
        op.execute(
            sa.text(
                """
                UPDATE approval_rules
                SET label = :label, detail = :detail, actions = CAST(:actions AS jsonb), parties = :parties
                WHERE key = :key
                """
            ).bindparams(**{name: row[name] for name in ("key", "label", "detail", "actions", "parties")})
        )
        op.execute(
            sa.text(
                """
                INSERT INTO approval_rules
                    (id, company_id, key, label, detail, enabled, threshold_minor, actions, parties, sort_order)
                SELECT gen_random_uuid(), company.id, :key, :label, :detail, :enabled, :threshold,
                       CAST(:actions AS jsonb), :parties, :position
                FROM companies AS company
                WHERE NOT EXISTS (
                    SELECT 1 FROM approval_rules AS r WHERE r.company_id = company.id AND r.key = :key
                )
                """
            ).bindparams(sa.bindparam("threshold", type_=sa.BigInteger()), **row)
        )
    # Before this, an agent that asks for selected actions always asked before an email went out.
    op.execute("UPDATE approval_rules SET enabled = true WHERE key = 'external-email'")


def downgrade() -> None:
    op.execute("DROP TRIGGER audit_seal ON audit_log")
    for signature in ("audit_check(uuid)", "audit_seal()", "audit_entry_text(audit_log)"):
        op.execute(f"DROP FUNCTION {signature}")
    op.drop_constraint(op.f("ck_approvals_needed_one_or_two"), "approvals", type_="check")
    for column in ("escalated_at", "needed", "approver", "counterparty", "kind", "reasons"):
        op.drop_column("approvals", column)
    op.add_column(
        "approval_rules",
        sa.Column("expression", postgresql.JSONB(astext_type=sa.Text()), autoincrement=False, nullable=True),
    )
    op.drop_constraint(op.f("ck_approval_rules_approvals_needed_one_or_two"), "approval_rules", type_="check")
    for column in ("approvals_needed", "approver", "party_names", "parties", "actions"):
        op.drop_column("approval_rules", column)
    op.drop_index(op.f("ix_approval_decisions_approval_id"), table_name="approval_decisions")
    op.drop_table("approval_decisions")
    op.drop_table("counterparties")
    op.drop_index("ix_audit_log_company_id_at", table_name="audit_log")
    op.drop_table("audit_log")

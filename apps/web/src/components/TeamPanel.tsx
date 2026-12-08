import { LogOut, Send, Trash2, X } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { client, errorMessage, unwrap, type Schemas } from "../lib/api";
import { shortDate } from "../lib/format";
import { ROLE_LABEL, ROLE_SUMMARY, grantableRoles, outranks, type Role } from "../lib/permissions";
import { useCan, useMembership, useSession } from "../store/useSession";
import { useStore } from "../store/useStore";
import { ConfirmDialog } from "./Common";
import { Button, IconButton } from "./ui/Button";
import { Field, Select, TextInput } from "./ui/Fields";

type Member = Schemas["MemberOut"];
type Invitation = Schemas["InvitationOut"];

type Loaded =
  { state: "loading" } | { state: "failed"; message: string } | { state: "ready"; members: Member[]; invitations: Invitation[] };

const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

/** Invitations are for people who manage the team; everyone else gets the member list only. */
async function fetchTeam(withInvitations: boolean): Promise<Loaded> {
  try {
    const [members, invitations] = await Promise.all([
      unwrap(client.GET("/api/v1/members")),
      withInvitations ? unwrap(client.GET("/api/v1/invitations")) : Promise.resolve([]),
    ]);
    return { state: "ready", members, invitations };
  } catch (failure) {
    return { state: "failed", message: errorMessage(failure) };
  }
}

function RoleOptions({ roles }: { roles: Role[] }) {
  return roles.map((role) => (
    <option key={role} value={role}>
      {ROLE_LABEL[role]}
    </option>
  ));
}

function InviteForm({ myRole, onInvited }: { myRole: Role; onInvited: () => void }) {
  const toast = useStore((s) => s.toast);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("operator");
  const [error, setError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const address = email.trim().toLowerCase();
    if (!EMAIL.test(address)) {
      setError("Enter an email address like name@company.com.");
      return;
    }
    setSending(true);
    setError(null);
    try {
      const created = await unwrap(client.POST("/api/v1/invitations", { body: { email: address, role } }));
      toast(
        created.emailSent
          ? `Invite sent to ${address}`
          : `Invite saved. No email went out: ask ${address} to sign up here with that address.`,
        created.emailSent ? "success" : "info",
      );
      setEmail("");
      onInvited();
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setSending(false);
    }
  };

  return (
    <form onSubmit={submit} noValidate className="border-t border-line pt-5">
      <h3 className="text-label">Invite someone</h3>
      <div className="mt-3 grid gap-3 sm:grid-cols-[minmax(0,1fr)_11rem_auto] sm:items-start">
        <Field label="Email address">
          {(id) => (
            <TextInput
              id={id}
              type="email"
              inputMode="email"
              autoComplete="off"
              value={email}
              placeholder="name@company.com"
              aria-invalid={error ? true : undefined}
              onChange={(e) => setEmail(e.target.value)}
            />
          )}
        </Field>
        <Field label="Role">
          {(id) => (
            <Select id={id} value={role} onChange={(e) => setRole(e.target.value as Role)}>
              <RoleOptions roles={grantableRoles(myRole)} />
            </Select>
          )}
        </Field>
        <Button type="submit" variant="primary" className="sm:mt-6.5" icon={<Send className="size-4" />} disabled={sending}>
          {sending ? "Sending…" : "Send invite"}
        </Button>
      </div>
      <p className="mt-2 text-caption text-ink-2">
        {ROLE_LABEL[role]}: {ROLE_SUMMARY[role].toLowerCase()}. Invites last 14 days.
      </p>
      {error && (
        <p role="alert" className="mt-2 text-caption text-bad">
          {error}
        </p>
      )}
    </form>
  );
}

/** Members, their roles and open invites for the active company. Needs sign-in. Remount it when the company changes. */
export function TeamPanel() {
  const me = useSession((s) => s.user);
  const reloadSession = useSession((s) => s.load);
  const membership = useMembership();
  const canManage = useCan("members.manage");
  const toast = useStore((s) => s.toast);

  const [data, setData] = useState<Loaded>({ state: "loading" });
  const [removing, setRemoving] = useState<Member | null>(null);

  // Bumped after every change, so the lists always show what the server holds.
  const [version, setVersion] = useState(0);
  const reload = () => setVersion((v) => v + 1);
  // Someone else changed the team (or joined it): load the lists again.
  const changedElsewhere = useStore((s) => s.teamChanges);

  useEffect(() => {
    let stale = false;
    void fetchTeam(canManage).then((result) => {
      if (!stale) setData(result);
    });
    return () => {
      stale = true;
    };
  }, [canManage, version, changedElsewhere]);

  if (!membership || !me) return null;
  const myRole = membership.role;
  const company = membership.company.name;

  const changeRole = async (member: Member, role: Role) => {
    try {
      await unwrap(client.PATCH("/api/v1/members/{user_id}", { params: { path: { user_id: member.userId } }, body: { role } }));
      toast(`${member.name}'s role is now ${ROLE_LABEL[role]}`);
    } catch (failure) {
      toast(errorMessage(failure), "failure");
    }
    reload();
  };

  const remove = async (member: Member) => {
    const self = member.userId === me.id;
    try {
      await unwrap(client.DELETE("/api/v1/members/{user_id}", { params: { path: { user_id: member.userId } } }));
      toast(self ? `You left ${company}` : `${member.name} removed from ${company}`, "info");
      if (self) await reloadSession();
      else reload();
    } catch (failure) {
      toast(errorMessage(failure), "failure");
    }
  };

  const cancelInvite = async (invitation: Invitation) => {
    try {
      await unwrap(client.DELETE("/api/v1/invitations/{invitation_id}", { params: { path: { invitation_id: invitation.id } } }));
      toast(`Invite to ${invitation.email} cancelled`, "info");
    } catch (failure) {
      toast(errorMessage(failure), "failure");
    }
    reload();
  };

  if (data.state === "loading") {
    return (
      <p role="status" className="text-body text-ink-2">
        Loading the team…
      </p>
    );
  }
  if (data.state === "failed") {
    return (
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p role="alert" className="text-body text-ink-2">
          {data.message}
        </p>
        <Button onClick={reload}>Try again</Button>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-6">
      <ul aria-label="Members" className="divide-y divide-line">
        {data.members.map((member) => {
          const self = member.userId === me.id;
          const editable = canManage && !self && !outranks(member.role, myRole);
          return (
            <li key={member.userId} className="flex flex-wrap items-center gap-x-4 gap-y-2 py-3 first:pt-0 last:pb-0">
              <div className="min-w-0 flex-1 basis-56">
                <p className="truncate text-label">
                  {member.name}
                  {self && <span className="font-normal text-ink-2"> (you)</span>}
                </p>
                <p className="truncate text-caption text-ink-2">
                  {member.email}, joined {shortDate(member.joinedAt)}
                </p>
              </div>
              {editable ? (
                <Select
                  aria-label={`Role of ${member.name}`}
                  className="w-36"
                  value={member.role}
                  onChange={(e) => void changeRole(member, e.target.value as Role)}
                >
                  <RoleOptions roles={grantableRoles(myRole)} />
                </Select>
              ) : (
                <span className="w-36 px-3 text-body text-ink-2">{ROLE_LABEL[member.role]}</span>
              )}
              <span className="flex size-9 items-center justify-center">
                {(editable || self) && (
                  <IconButton label={self ? `Leave ${company}` : `Remove ${member.name}`} onClick={() => setRemoving(member)}>
                    {self ? <LogOut className="size-4" /> : <Trash2 className="size-4" />}
                  </IconButton>
                )}
              </span>
            </li>
          );
        })}
      </ul>

      {canManage && data.invitations.length > 0 && (
        <div className="border-t border-line pt-5">
          <h3 className="text-label">Invited, not joined yet</h3>
          <ul aria-label="Open invites" className="mt-2 divide-y divide-line">
            {data.invitations.map((invitation) => (
              <li key={invitation.id} className="flex flex-wrap items-center gap-x-4 gap-y-1 py-2.5 last:pb-0">
                <div className="min-w-0 flex-1 basis-56">
                  <p className="truncate text-label font-normal">{invitation.email}</p>
                  <p className="text-caption text-ink-2">
                    {ROLE_LABEL[invitation.role]},{" "}
                    {invitation.expired ? "expired. Invite again to renew." : `expires ${shortDate(invitation.expiresAt)}`}
                  </p>
                </div>
                <Button size="sm" variant="ghost" icon={<X className="size-3.5" />} onClick={() => void cancelInvite(invitation)}>
                  Cancel invite
                </Button>
              </li>
            ))}
          </ul>
        </div>
      )}

      {canManage ? (
        <InviteForm myRole={myRole} onInvited={reload} />
      ) : (
        <p className="border-t border-line pt-5 text-caption text-ink-2">Only owners and admins can invite people or change roles.</p>
      )}

      {removing &&
        (removing.userId === me.id ? (
          <ConfirmDialog
            danger
            title={`Leave ${company}?`}
            body="You lose access to this company straight away. An owner or admin can invite you back."
            confirmLabel="Leave company"
            onClose={() => setRemoving(null)}
            onConfirm={() => void remove(removing)}
          />
        ) : (
          <ConfirmDialog
            danger
            title={`Remove ${removing.name} from ${company}?`}
            body="They lose access to this company straight away. You can invite them again later."
            confirmLabel="Remove member"
            onClose={() => setRemoving(null)}
            onConfirm={() => void remove(removing)}
          />
        ))}
    </div>
  );
}

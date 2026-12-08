import { useEffect, type ReactNode } from "react";
import { CompanyForm } from "../components/CompanyForm";
import { Logo } from "../components/Logo";
import { Button } from "../components/ui/Button";
import { useSession } from "../store/useSession";

/** Full-page frame for everything shown before the app itself: sign-in, loading, first-run. */
export function AuthFrame({ children }: { children: ReactNode }) {
  return (
    <div className="flex min-h-dvh flex-col items-center bg-paper px-4 py-12 sm:py-16">
      <div className="mb-8 flex items-center gap-2.5">
        <Logo />
        <span className="text-heading">Opsdesk</span>
      </div>
      {children}
    </div>
  );
}

export function LoadingScreen({ label }: { label: string }) {
  return (
    <AuthFrame>
      <p role="status" className="text-body text-ink-2">
        {label}
      </p>
    </AuthFrame>
  );
}

function Card({ children }: { children: ReactNode }) {
  return <div className="w-full max-w-md rounded-xl border border-line bg-surface p-6">{children}</div>;
}

function CreateCompanyScreen({ email, onSignOut }: { email: string; onSignOut?: () => void }) {
  return (
    <AuthFrame>
      <Card>
        <h1 className="text-title">Set up your company</h1>
        <p className="mt-2 mb-6 text-body text-ink-2">
          You are signed in as {email} and not in a company yet. Create one to start. If a colleague was going to invite you, ask them to
          send the invite to this address, then reload.
        </p>
        <CompanyForm
          submitLabel="Create company"
          footer={
            onSignOut && (
              <Button variant="ghost" onClick={onSignOut}>
                Sign out
              </Button>
            )
          }
        />
      </Card>
    </AuthFrame>
  );
}

interface ProblemAction {
  label: string;
  onSelect: () => void;
  primary?: boolean;
}

/** Something stopped the person before the app: what happened, and the ways forward. */
export function ProblemScreen({ title, message, actions }: { title: string; message: string; actions: ProblemAction[] }) {
  return (
    <AuthFrame>
      <Card>
        <h1 className="text-title">{title}</h1>
        <p role="alert" className="mt-2 text-body text-ink-2">
          {message}
        </p>
        <div className="mt-6 flex flex-wrap justify-end gap-2">
          {actions.map((action) => (
            <Button key={action.label} variant={action.primary ? "primary" : "ghost"} onClick={action.onSelect}>
              {action.label}
            </Button>
          ))}
        </div>
      </Card>
    </AuthFrame>
  );
}

/**
 * Stands between a signed-in user and the app: loads who they are and which companies they are in,
 * and asks for a company when they have none.
 */
export function SessionGate({ children, onSignOut }: { children: ReactNode; onSignOut?: () => void }) {
  const status = useSession((s) => s.status);
  const error = useSession((s) => s.error);
  const errorCode = useSession((s) => s.errorCode);
  const user = useSession((s) => s.user);
  const hasCompany = useSession((s) => s.companyId !== null);
  const load = useSession((s) => s.load);

  useEffect(() => {
    if (useSession.getState().status === "idle") void load();
  }, [load]);

  if (status === "failed") {
    const retry = { label: "Try again", primary: true, onSelect: () => void load() };
    // No sign-in is configured in this build and the API has no development user. Only a developer sees this.
    if (!onSignOut && errorCode === "unauthorized") {
      return (
        <ProblemScreen
          title="Sign-in is not set up"
          message="This build has no sign-in and the API is not accepting requests without one. For local development, set OPSDESK_DEV_LOGIN_EMAIL in apps/api/.env and restart the API. To use real sign-in, set VITE_CLERK_PUBLISHABLE_KEY in apps/web/.env."
          actions={[retry]}
        />
      );
    }
    return (
      <ProblemScreen
        title="We couldn't load your account"
        message={error ?? ""}
        actions={onSignOut ? [{ label: "Sign out", onSelect: onSignOut }, retry] : [retry]}
      />
    );
  }
  if (status !== "ready" || !user) return <LoadingScreen label="Loading your account…" />;
  if (!hasCompany) return <CreateCompanyScreen email={user.email} onSignOut={onSignOut} />;
  return children;
}

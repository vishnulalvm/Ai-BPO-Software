import { ClerkFailed, ClerkLoading, ClerkProvider, Show, SignIn, SignUp, getToken, useClerk } from "@clerk/react";
import { useEffect, type ReactNode } from "react";
import { setTokenSource } from "../lib/api";
import { CLERK_PUBLISHABLE_KEY } from "../lib/auth";
import { useSession } from "../store/useSession";
import { AuthFrame, LoadingScreen, ProblemScreen, SessionGate } from "./screens";

setTokenSource(() => getToken());

/** An invitation email links back here with a ticket. Only the sign-up form can redeem it. */
const invited = new URLSearchParams(window.location.search).has("__clerk_ticket");

function SignInScreen() {
  // Signed out: forget the last person's account before anyone else signs in on this tab.
  const clear = useSession((s) => s.clear);
  useEffect(() => clear(), [clear]);

  return (
    <AuthFrame>
      <h1 className="sr-only">Sign in to Opsdesk</h1>
      {invited ? <SignUp routing="hash" /> : <SignIn routing="hash" withSignUp />}
    </AuthFrame>
  );
}

function SignedIn({ children }: { children: ReactNode }) {
  const clerk = useClerk();
  const setAccount = useSession((s) => s.setAccount);

  useEffect(() => {
    setAccount({ signOut: () => void clerk.signOut(), manageAccount: () => clerk.openUserProfile() });
    return () => setAccount(null);
  }, [clerk, setAccount]);

  return <SessionGate onSignOut={() => void clerk.signOut()}>{children}</SessionGate>;
}

/** Sign-in with Clerk. Loaded only when a publishable key is set, so builds without one carry none of it. */
export default function ClerkGate({ children }: { children: ReactNode }) {
  return (
    <ClerkProvider publishableKey={CLERK_PUBLISHABLE_KEY} afterSignOutUrl="/">
      <ClerkLoading>
        <LoadingScreen label="Loading…" />
      </ClerkLoading>
      <ClerkFailed>
        <ProblemScreen
          title="We couldn't load sign-in"
          message="Check your connection, and switch off any ad or tracker blocker for this site. Then reload."
          actions={[{ label: "Reload", primary: true, onSelect: () => window.location.reload() }]}
        />
      </ClerkFailed>
      <Show when="signed-out">
        <SignInScreen />
      </Show>
      <Show when="signed-in">
        <SignedIn>{children}</SignedIn>
      </Show>
    </ClerkProvider>
  );
}

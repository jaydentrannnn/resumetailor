import { useEffect, useState, type ReactNode } from "react";
import { acceptNotice, fetchConfig, getAccount, signOut, type Account } from "../api";
import { LogoMark } from "../components/LogoMark";
import { Button } from "../components/ui";
import { onAppEvent } from "../lib/appEvents";
import { startAdaptivePoll } from "../lib/adaptivePoll";
import { ApiError, describe } from "../lib/errors";

import { AccountContext } from "./accountState";

/** Desktop stand-in when `/api/account` is absent: the rest of the app stays as it is today. */
const DESKTOP_ACCOUNT: Account = {
  server: false,
  name: "",
  role: "member",
  admin_page: false,
  notice_needed: false,
  ai: null,
  mail_allowed: true,
  job_search_allowed: true,
  nightly_allowed: true,
  nightly_limit: null,
  storage_mb: null,
  storage_used_mb: null,
};

/** Load `/api/account` before any other data, and hold the join notice in front of the app. */
export function AccountGate({ children }: { children: ReactNode }) {
  const [account, setAccount] = useState<Account>();
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let live = true;
    const poll = startAdaptivePoll(async () => {
      if (document.visibilityState === "hidden") return false;
      try {
        const next = await getAccount();
        if (live) setAccount(next);
        if (!next.server) poll.stop();
      } catch (err) {
        // A desktop whose account route is not deployed yet must still open.
        if (err instanceof ApiError && err.status === 404) {
          try {
            const config = await fetchConfig();
            if (!config.server) {
              if (live) setAccount(DESKTOP_ACCOUNT);
              poll.stop();
              return false;
            }
          } catch {
            /* fall through to the account error */
          }
        }
        if (live) setError(describe(err).detail);
      }
      return false;
    });
    const off = onAppEvent("rt:notice-needed", () =>
      setAccount((old) => old && { ...old, notice_needed: true }),
    );
    return () => {
      live = false;
      poll.stop();
      off();
    };
  }, [attempt]);

  if (!account)
    return (
      <main className="flex min-h-screen items-center justify-center gap-3 px-6 text-sm text-ink-muted">
        {error ? (
          <>
            <p role="alert">{error}</p>
            <Button
              onClick={() => {
                setError("");
                setAttempt(attempt + 1);
              }}
            >
              Try again
            </Button>
          </>
        ) : (
          <>
            <LogoMark /> Loading…
          </>
        )}
      </main>
    );
  if (account.notice_needed)
    return (
      <JoinNotice
        accepted={(next) => {
          setAccount(next);
          setAttempt((n) => n + 1);
        }}
      />
    );
  return (
    <AccountContext.Provider value={account.server ? account : null}>
      {children}
    </AccountContext.Provider>
  );
}

/** Sign out of this browser, following `sign_out_url` when the server sends one. */
export function SignOutButton({ disabled = false }: { disabled?: boolean }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function leave() {
    setBusy(true);
    try {
      const { sign_out_url } = await signOut();
      if (sign_out_url) window.location.assign(sign_out_url);
      else window.location.reload();
    } catch (err) {
      setError(describe(err).detail);
      setBusy(false);
    }
  }
  return (
    <>
      <Button variant="plain" disabled={disabled} loading={busy} onClick={leave}>
        Sign out
      </Button>
      {error && (
        <p role="alert" className="text-sm text-danger">
          {error}
        </p>
      )}
    </>
  );
}

/** Full-page notice a new member must accept before setup or any other data loads. */
function JoinNotice({ accepted }: { accepted: (next: Account) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function accept() {
    setBusy(true);
    try {
      accepted(await acceptNotice());
    } catch (err) {
      setError(describe(err).detail);
      setBusy(false);
    }
  }
  return (
    <main className="mx-auto flex min-h-screen max-w-xl flex-col justify-center gap-5 px-6 py-10">
      <p className="flex items-center gap-2 font-display font-semibold">
        <LogoMark /> ResumeTailor
      </p>
      <h1 className="rt-title">Before you join</h1>
      <div className="space-y-4 text-sm leading-relaxed text-ink-2">
        <p>
          The person who invited you runs this server. They can open your resumes and applications.
          Each time they do, the server records it.
        </p>
        <p>
          The admin page doesn’t show them your email text or passwords. They own the computer, so
          they could still read anything stored on it.
        </p>
        <p>
          If you leave, the server deletes your keys right away and keeps your work for one year
          before deleting it.
        </p>
      </div>
      {error && (
        <p role="alert" className="text-sm text-danger">
          {error}
        </p>
      )}
      <div className="flex flex-wrap gap-2 border-t border-line pt-5">
        <Button loading={busy} onClick={accept}>
          Accept and continue
        </Button>
        <SignOutButton disabled={busy} />
      </div>
    </main>
  );
}

import { useState } from "react";
import { Link } from "react-router-dom";
import {
  changePerson,
  changePersonKey,
  getWork,
  makeLaptopCode,
  makeSignInLink,
  removeMailbox,
  removePerson,
  signOutPerson,
  type AdminPerson,
  type Work,
} from "../../api";
import { CopyButton } from "../../components/CopyButton";
import { Button, Field, Modal, SettingRow, StatusChip, Tile } from "../../components/ui";
import { when } from "../../lib/admin";
import { useConfirm } from "../../state/confirmState";
import { KeyRow } from "./Keys";
import { PersonForm, PersonStatus } from "./PersonForm";
import { PermissionsForm } from "./PermissionsForm";
import { WorkView } from "./WorkView";
import { useAction } from "./useAdmin";

type Props = { person: AdminPerson; changed: (p: AdminPerson) => void };
export function Person({ person: p, changed, removed }: Props & { removed: () => void }) {
  const { confirm } = useConfirm();
  const { busy, run } = useAction();
  const [editing, setEditing] = useState(false);
  const [removing, setRemoving] = useState(false);
  const [work, setWork] = useState<Work>();
  const paused = p.status === "paused";
  async function toggle() {
    if (
      !paused &&
      !(await confirm({
        title: `Pause ${p.name}?`,
        message: "They won’t be able to sign in or run jobs until you resume their account.",
        confirmLabel: "Pause account",
      }))
    )
      return;
    await run(async () =>
      changed(await changePerson(p.id, { status: paused ? "active" : "paused" })),
    );
  }
  async function disconnect() {
    if (
      await confirm({
        title: "Remove mailbox?",
        message:
          "This deletes the saved password and stops email checks. Messages stay in their mailbox.",
        tone: "danger",
        confirmLabel: "Remove mailbox",
      })
    )
      await run(async () => changed(await removeMailbox(p.id)), "Mailbox removed");
  }
  return (
    <>
      {work && <WorkView work={work} id={p.id} back={() => setWork(undefined)} />}
      <div hidden={!!work} className="space-y-9">
        <Tile
          eyebrow={
            <Link className="rt-link mb-2 inline-block" to="/admin">
              ← People
            </Link>
          }
          title={p.name}
          meta={<PersonStatus person={p} />}
          actions={
            <>
              <Button variant="plain" onClick={() => setEditing(true)}>
                Edit account
              </Button>
              {!p.me && (
                <Button variant="plain" disabled={busy} onClick={toggle}>
                  {paused ? "Resume account" : "Pause account"}
                </Button>
              )}
            </>
          }
        >
          <p className="text-ink-2">
            {p.role === "admin" ? "Admin" : "Member"} · {p.email || "No email address"}
          </p>
          <div className="mt-4 space-y-2">
            <Button
              variant="plain"
              disabled={busy}
              onClick={() =>
                run(async () => {
                  setWork(await getWork(p.id));
                  window.scrollTo(0, 0);
                })
              }
            >
              View work
            </Button>
            <p className="text-xs text-ink-muted">
              Opening resumes and applications is recorded in the log.
            </p>
          </div>
        </Tile>
        <SignIns person={p} changed={changed} />
        <PermissionsForm person={p} changed={changed} />
        <Tile title="Keys and mailbox">
          <div>
            {p.keys.map((k) => (
              <KeyRow
                key={k.name}
                {...k}
                save={async (value) => changed(await changePersonKey(p.id, k.name, value))}
              />
            ))}
            <SettingRow label="Mailbox" layout="action">
              <StatusChip tone={p.mailbox ? "done" : "muted"}>
                {p.mailbox ? "Set" : "Not set"}
              </StatusChip>
              {p.mailbox && (
                <Button variant="danger" disabled={busy} onClick={disconnect}>
                  Remove mailbox
                </Button>
              )}
            </SettingRow>
          </div>
        </Tile>
        {!p.me && (
          <SettingRow label="Remove account" layout="action">
            <Button variant="danger" onClick={() => setRemoving(true)}>
              Remove person
            </Button>
          </SettingRow>
        )}
      </div>
      {editing && (
        <PersonForm
          person={p}
          close={() => setEditing(false)}
          saved={(next) => {
            changed(next);
            setEditing(false);
          }}
        />
      )}
      {removing && <Removal person={p} close={() => setRemoving(false)} removed={removed} />}
    </>
  );
}

function SignIns({ person: p, changed }: Props) {
  const { confirm } = useConfirm();
  const { busy, run } = useAction();
  const [secret, setSecret] = useState<{ value: string; expires?: string }>();
  async function endBrowsers() {
    if (
      await confirm({
        title: "Sign out all browsers?",
        message: "They need to sign in again. The laptop app stays connected.",
        confirmLabel: "Sign out browsers",
        tone: "danger",
      })
    )
      await run(
        async () => changed(await signOutPerson(p.id, { kind: "browser" })),
        "Browsers signed out",
      );
  }
  async function code() {
    if (
      p.laptop &&
      !(await confirm({
        title: "Replace laptop code?",
        message:
          "The current code will stop working immediately. They’ll need the new code to reconnect.",
        tone: "danger",
        confirmLabel: "Replace code",
      }))
    )
      return;
    await run(async () => {
      const { code } = await makeLaptopCode(p.id);
      changed({ ...p, laptop: true });
      setSecret({ value: code });
    });
  }
  return (
    <Tile title="Sign-ins">
      <div>
        <SettingRow
          label="Browsers"
          layout="action"
          description={`Last seen ${when(p.last_seen_at)}`}
        >
          {p.last_seen_at && (
            <Button disabled={busy} variant="plain" onClick={endBrowsers}>
              Sign out browsers
            </Button>
          )}
          <Button
            disabled={busy || p.status === "paused"}
            onClick={() =>
              run(async () => {
                const link = await makeSignInLink(p.id);
                setSecret({ value: link.url, expires: link.expires_at });
              })
            }
          >
            Make sign-in link
          </Button>
        </SettingRow>
        <SettingRow label="Laptop app" layout="action">
          <Button disabled={busy || p.status === "paused"} variant="plain" onClick={code}>
            {p.laptop ? "Replace laptop code" : "Make laptop code"}
          </Button>
        </SettingRow>
      </div>
      {secret && (
        <Modal
          title={secret.expires ? "Sign-in link" : "Laptop code"}
          onClose={() => setSecret(undefined)}
        >
          <div className="mt-4 space-y-4 text-sm">
            <p>This is shown only once. Only give this to {p.name}.</p>
            <p className="select-all break-all bg-panel p-3 font-mono text-xs">{secret.value}</p>
            {secret.expires && (
              <>
                <p>Works once, until {when(secret.expires)}.</p>
                <p>
                  This link works only on the private address. Someone with an email signs in at the
                  public address and needs no link.
                </p>
              </>
            )}
            <div className="flex justify-end gap-2">
              <CopyButton text={secret.value} label={secret.expires ? "Copy link" : "Copy code"} />
              <Button onClick={() => setSecret(undefined)}>Done</Button>
            </div>
          </div>
        </Modal>
      )}
    </Tile>
  );
}

function Removal({
  person,
  close,
  removed,
}: {
  person: AdminPerson;
  close: () => void;
  removed: () => void;
}) {
  const [confirm, setConfirm] = useState("");
  const { busy, run } = useAction();
  return (
    <Modal title="Remove this person?" onClose={close}>
      <form
        className="mt-4 space-y-4 text-sm [overflow-wrap:anywhere]"
        onSubmit={(e) => {
          e.preventDefault();
          if (confirm === person.name)
            void run(async () => {
              await removePerson(person.id, { confirm });
              removed();
            }, "Account removed");
        }}
      >
        <p>
          Their keys, mailbox password and sign-ins are deleted immediately. Their work is kept for
          one year, then deleted.
        </p>
        <p>Nightly backups keep everything for about four weeks.</p>
        <Field label={`Type ${person.name} to confirm`}>
          <input
            autoComplete="off"
            className="field w-full"
            value={confirm}
            onChange={(e) => setConfirm(e.target.value)}
          />
        </Field>
        <div className="flex justify-end gap-2">
          <Button variant="plain" onClick={close}>
            Cancel
          </Button>
          <Button type="submit" variant="danger" loading={busy} disabled={confirm !== person.name}>
            Remove person
          </Button>
        </div>
      </form>
    </Modal>
  );
}

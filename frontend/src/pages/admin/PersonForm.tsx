import { useState } from "react";
import { addPerson, changePerson, type AdminPerson, type NewPerson } from "../../api";
import { Button, Field, Modal, StatusChip } from "../../components/ui";
import { useAction } from "./useAdmin";

export function PersonStatus({ person: p }: { person: AdminPerson }) {
  return p.status === "paused" ? (
    <StatusChip tone="muted">Paused</StatusChip>
  ) : p.role === "member" && !p.notice_accepted_at ? (
    <StatusChip tone="attention">Invited</StatusChip>
  ) : (
    <StatusChip tone="ready">Active</StatusChip>
  );
}

export function PersonForm({
  person,
  saved,
  close,
}: {
  person?: AdminPerson;
  saved: (p: AdminPerson) => void;
  close: () => void;
}) {
  const { busy, run } = useAction();
  const [name, setName] = useState(person?.name ?? "");
  const [role, setRole] = useState(person?.role ?? "member");
  const [email, setEmail] = useState(person?.email ?? "");
  async function save() {
    const data: NewPerson = { name: name.trim(), email: email.trim() || null, role };
    saved(person ? await changePerson(person.id, data) : await addPerson(data));
  }
  return (
    <Modal title={person ? "Edit account" : "Add person"} onClose={close}>
      <form
        className="mt-4 space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          void run(save);
        }}
      >
        <Field label="Name">
          <input
            className="field w-full"
            required
            maxLength={200}
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
        </Field>
        <Field label="Email (optional)">
          <input
            className="field w-full"
            type="email"
            maxLength={254}
            value={email}
            onChange={(e) => setEmail(e.target.value)}
          />
        </Field>
        <Field label="Role">
          <select
            className="field w-full"
            value={role}
            disabled={person?.me}
            onChange={(e) => setRole(e.target.value as AdminPerson["role"])}
          >
            <option value="member">Member</option>
            <option value="admin">Admin</option>
          </select>
        </Field>
        {role === "admin" && person?.role !== "admin" && (
          <p className="text-sm text-attn">
            Admins can change accounts and open everyone’s resumes and applications.
          </p>
        )}
        <div className="flex justify-end gap-2">
          <Button variant="plain" onClick={close}>
            Cancel
          </Button>
          <Button type="submit" loading={busy} disabled={!name.trim()}>
            {person ? "Save changes" : "Add person"}
          </Button>
        </div>
      </form>
    </Modal>
  );
}

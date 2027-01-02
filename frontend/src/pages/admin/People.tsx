import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { getPeople, type AdminPerson, type LastRun } from "../../api";
import { Button, Tile, TruncatedText } from "../../components/ui";
import { monthlyUsage, when } from "../../lib/admin";
import { relativeTime } from "../../lib/sources";
import { Person } from "./Person";
import { Pending, ReadList } from "./ReadList";
import { PersonForm, PersonStatus } from "./PersonForm";
import { useAdminData } from "./useAdmin";

const jobsActive = (people: AdminPerson[]) =>
  people.some((p) => p.jobs_running + p.jobs_waiting > 0);

function seen(at: string | null) {
  return (
    <span className="font-mono text-xs" title={when(at)}>
      {relativeTime(at) || "Never"}
    </span>
  );
}
function last(run: LastRun) {
  return (
    <>
      {seen(run.at)}
      {run.error && (
        <TruncatedText text={run.error} label="Error" className="text-xs text-danger" />
      )}
    </>
  );
}
export function People() {
  const [params, setParams] = useSearchParams();
  const id = params.get("person");
  const [adding, setAdding] = useState(false);
  const list = useAdminData(getPeople, id ? undefined : jobsActive);
  const people = list.data;
  if (!people) return <Pending {...list} />;
  const person = people.find((p) => p.id === id);
  if (person)
    return (
      <Person
        key={person.id}
        person={person}
        changed={(next) =>
          list.setData((current) => current?.map((p) => (p.id === next.id ? next : p)))
        }
        removed={() => {
          list.setData(people.filter((p) => p.id !== id));
          setParams({}, { replace: true });
        }}
      />
    );
  return (
    <Tile title="People" actions={<Button onClick={() => setAdding(true)}>Add person</Button>}>
      {list.error && (
        <p role="status" className="mb-3 text-attn">
          Reconnecting. Showing the last update.
        </p>
      )}
      <ReadList
        rows={people}
        id={(p) => p.id}
        empty="No accounts yet."
        columns={[
          {
            id: "name",
            heading: "Name",
            cell: (p) => (
              <>
                <Link
                  className="rt-link font-medium"
                  to={{ search: "?person=" + encodeURIComponent(p.id) }}
                >
                  {p.name}
                </Link>
                {p.me ? " (you)" : ""}
                <p className="text-xs text-ink-muted">{p.role === "admin" ? "Admin" : "Member"}</p>
              </>
            ),
          },
          { id: "status", heading: "Status", cell: (p) => <PersonStatus person={p} /> },
          { id: "seen", heading: "Last seen", cell: (p) => seen(p.last_seen_at) },
          {
            id: "ai",
            heading: "AI this month",
            cell: (p) =>
              p.permissions.ai === "granted" ? (
                <span className="font-mono text-xs">
                  {monthlyUsage(p.used_usd, p.permissions.monthly_usd)}
                </span>
              ) : p.permissions.ai === "own" ? (
                "Own key"
              ) : (
                "Off"
              ),
          },
          {
            id: "jobs",
            heading: "Jobs now",
            cell: (p) => (
              <>
                <span>
                  {p.jobs_running} running{p.jobs_waiting ? ` · ${p.jobs_waiting} waiting` : ""}
                </span>
                {p.last_error.error && (
                  <TruncatedText
                    text={p.last_error.error}
                    label="Resume error"
                    className="text-xs text-danger"
                  />
                )}
              </>
            ),
          },
          { id: "night", heading: "Nightly run", cell: (p) => last(p.last_nightly) },
          { id: "mail", heading: "Mail check", cell: (p) => last(p.last_mail_check) },
        ]}
      />
      {adding && (
        <PersonForm
          close={() => setAdding(false)}
          saved={(next) => {
            list.setData([...people, next]);
            setAdding(false);
            setParams({ person: next.id });
          }}
        />
      )}
    </Tile>
  );
}

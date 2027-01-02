import { useState } from "react";
import { workPdf, type Work } from "../../api";
import { Button, Tile, Tabs } from "../../components/ui";
import { when } from "../../lib/admin";
import { ReadList } from "./ReadList";

export function WorkView({ work, id, back }: { work: Work; id: string; back: () => void }) {
  const [selected, setSelected] = useState(work.profiles[0]?.id);
  const profile = work.profiles.find((p) => p.id === selected);
  return (
    <>
      <Tile
        title={work.person + "’s work"}
        description="Read only. Each time you open this work, the server records it."
        actions={
          <Button variant="plain" onClick={back}>
            Back to account
          </Button>
        }
      >
        {profile ? (
          <Tabs
            label="Profiles"
            items={work.profiles.map((p) => ({ id: p.id, label: p.label }))}
            value={selected}
            onChange={setSelected}
          />
        ) : (
          <p>No profiles yet.</p>
        )}
      </Tile>
      {profile && (
        <div role="tabpanel" className="space-y-9">
          <Tile title="Resumes">
            <ReadList
              rows={profile.resumes}
              id={(r) => r.run}
              empty="No resumes yet."
              columns={[
                {
                  id: "job",
                  heading: "Position",
                  cell: (r) => (
                    <>
                      {r.role || "Untitled"}
                      <p className="text-xs text-ink-muted">{r.company}</p>
                    </>
                  ),
                },
                {
                  id: "date",
                  heading: "Created",
                  cell: (r) => <span className="font-mono text-xs">{when(r.created_at)}</span>,
                },
                { id: "status", heading: "Status", cell: (r) => r.status.replaceAll("_", " ") },
                {
                  id: "files",
                  heading: "PDFs",
                  cell: (r) => (
                    <div className="flex flex-wrap gap-3">
                      {r.files.length
                        ? r.files.map((file) => (
                            <a
                              key={file}
                              className="rt-link"
                              href={workPdf(id, r, file)}
                              target="_blank"
                              rel="noreferrer"
                            >
                              {file === "resume.pdf" ? "Resume" : "Cover letter"}
                            </a>
                          ))
                        : "No PDF"}
                    </div>
                  ),
                },
              ]}
            />
          </Tile>
          <Tile title="Applications">
            <ReadList
              rows={profile.applications}
              id={(a) => a.id}
              empty="No applications yet."
              columns={[
                { id: "company", heading: "Company", cell: (a) => a.company },
                {
                  id: "role",
                  heading: "Role",
                  cell: (a) => (
                    <>
                      {/^https?:\/\//i.test(a.posting_url) ? (
                        <a
                          className="rt-link"
                          href={a.posting_url}
                          target="_blank"
                          rel="noreferrer"
                        >
                          {a.role || "Posting"}
                        </a>
                      ) : (
                        a.role
                      )}
                      <p className="text-xs text-ink-muted">{a.location}</p>
                    </>
                  ),
                },
                { id: "status", heading: "Status", cell: (a) => a.status.replaceAll("_", " ") },
                {
                  id: "date",
                  heading: "Sent",
                  cell: (a) => (
                    <span className="font-mono text-xs">
                      {a.sent_at ? when(a.sent_at) : "Not sent"}
                    </span>
                  ),
                },
              ]}
            />
          </Tile>
        </div>
      )}
    </>
  );
}

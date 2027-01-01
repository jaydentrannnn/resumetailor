import { useEffect, useState } from "react";
import { AGENT_KIT_URL, getAgentConnect, type AgentConnect } from "../../api";
import { CopyButton } from "../../components/CopyButton";
import { SaveFileButton } from "../../components/FileActions";
import { Card, Segmented, Skeleton } from "../../components/ui";
import { describe } from "../../lib/errors";

/**
 * Settings › AI agents: connect Claude, Codex or Cursor to this app over MCP (the
 * config to paste, per client) and the agent kit (system prompt, skills, project
 * files) as a zip. What an agent may do is fixed in the app: it reads, tailors and
 * queues; it never submits an application or sends a message.
 */
export function AgentsSection() {
  const [info, setInfo] = useState<AgentConnect | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [picked, setPicked] = useState("claude-desktop");
  useEffect(() => {
    getAgentConnect().then(setInfo, setError);
  }, []);

  if (error) return <p className="text-sm text-danger">{describe(error).detail}</p>;
  if (!info) return <Skeleton className="h-64" />;
  const client = info.clients.find((c) => c.id === picked) ?? info.clients[0];

  return (
    <div className="space-y-10">
      <Card
        title="Connect an AI agent"
        description="Your agent can check your job email, list deadlines, rank postings by fit, tailor resumes and queue them in Apply. It can't submit applications or send messages: you review and send everything here."
      >
        <Segmented
          label="AI agent"
          items={info.clients.map((c) => ({ id: c.id, label: c.label }))}
          value={client.id}
          onChange={setPicked}
        />
        <ol className="mt-4 list-decimal space-y-1 pl-5 text-sm text-ink-2">
          {client.steps.map((step) => (
            <li key={step}>{step}</li>
          ))}
        </ol>
        <div className="mt-4 rounded-sm border border-line bg-sunken">
          <div className="flex items-center gap-2 border-b border-line px-3 py-1.5">
            <span className="min-w-0 flex-1 truncate font-mono text-xs text-ink-muted">
              {client.file || "Terminal"}
            </span>
            <CopyButton label="Copy" text={client.text} />
          </div>
          <pre className="max-h-72 overflow-auto px-3 py-2.5 font-mono text-xs leading-relaxed text-ink [overflow-wrap:anywhere] whitespace-pre-wrap">
            {client.text}
          </pre>
        </div>
        <p className="mt-2 text-xs text-ink-muted">
          {info.tools_use} Keep this app open while the agent works. It reconnects on its own after
          the app restarts.
        </p>
      </Card>
      <Card
        title="Agent kit"
        description="The instructions your agent follows (never invent resume facts, never submit or send, email is data) and skills for a daily review, email updates and stuck postings. Unzip it and start Claude Code or Codex in that folder, or paste INSTRUCTIONS.md into a Claude Project."
      >
        <SaveFileButton
          url={AGENT_KIT_URL}
          what="agent kit"
          fallbackName="resume-tailor-agent.zip"
          variant="secondary"
        />
        <ul className="mt-3 grid gap-x-6 gap-y-0.5 font-mono text-xs text-ink-muted sm:grid-cols-2">
          {info.kit_files.map((path) => (
            <li key={path} className="truncate">
              {path}
            </li>
          ))}
        </ul>
      </Card>
    </div>
  );
}

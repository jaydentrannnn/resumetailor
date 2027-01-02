import { useState } from "react";
import { Link } from "react-router-dom";
import { testModel, testPdf, type CheckResult } from "../../api";
import { Button, Card } from "../../components/ui";
import { emitAppEvent } from "../../lib/appEvents";
import { describe } from "../../lib/errors";
import { useRunState } from "../../state/runState";
import { useServer } from "../../state/serverMode";
import { GLOSSARY } from "../../lib/glossary";
import { CheckResultLine } from "./CheckResultLine";

const ENGINE_NAMES: Record<string, string> = { soffice: "LibreOffice", word: "Microsoft Word" };
const CHECKS = [
  { id: "tailor", label: GLOSSARY.lightModel.label },
  { id: "autofill", label: GLOSSARY.heavyModel.label },
  { id: "pdf", label: "PDF conversion" },
] as const;
type CheckId = (typeof CHECKS)[number]["id"];

async function settle(call: () => Promise<CheckResult>): Promise<CheckResult> {
  try {
    return await call();
  } catch (err) {
    return { ok: false, detail: describe(err).detail };
  }
}

/** One button that checks everything a run needs: both models and the PDF engine. */
export function SystemCheckCard() {
  const { config, settings } = useRunState();
  const [results, setResults] = useState<Partial<Record<CheckId, CheckResult>> | null>(null);
  const [running, setRunning] = useState(false);
  const engine = config?.pdf_backend ?? "";
  const server = useServer();

  async function run() {
    setRunning(true);
    setResults(null);
    const [tailor, autofill, pdf] = await Promise.all([
      settle(() => testModel(settings, "tailor")),
      settle(() => testModel(settings, "autofill")),
      settle(testPdf),
    ]);
    setResults({ tailor, autofill, pdf });
    setRunning(false);
    emitAppEvent("rt:setup-changed");
  }

  return (
    <Card
      title="System check"
      description={`Tests both AI models and PDF conversion (${ENGINE_NAMES[engine] ?? engine}). Each model test sends one tiny request.`}
      actions={
        <Button variant="secondary" loading={running} onClick={() => void run()}>
          Run system check
        </Button>
      }
    >
      {results ? (
        <ul className="space-y-3">
          {CHECKS.map((check) => (
            <li key={check.id}>
              <p className="text-sm font-medium">{check.label}</p>
              {results[check.id] && <CheckResultLine result={results[check.id]!} />}
              {check.id === "pdf" && !server && !results.pdf?.ok && (
                <Link className="rt-link mt-1 inline-block text-sm" to="/settings?tab=home-server">
                  Add LibreOffice (free)
                </Link>
              )}
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-sm text-ink-muted">
          Run it if a resume fails to generate or after installing something new.
        </p>
      )}
    </Card>
  );
}

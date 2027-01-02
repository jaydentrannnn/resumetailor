import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { getComponents, getOnboarding, type ComponentPart } from "../../../api";
import { ConnectServer } from "../../../components/ConnectServer";
import { Tile } from "../../../components/ui";
import { addPdfMakerIfMissing, megabytes, missingPdfMaker } from "../../../lib/components";
import { describe } from "../../../lib/errors";
import { StepFrame, type StepNav } from "../StepFrame";

/** The very first question: this computer does the work, or a server does. */
export function PlaceStep({ nav }: { nav: StepNav }) {
  const navigate = useNavigate();
  const [place, setPlace] = useState<"" | "here" | "server">("");
  const [missing, setMissing] = useState<ComponentPart>();
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getComponents()
      .then((info) => setMissing(missingPdfMaker(info)))
      .catch(() => undefined);
  }, []);

  /** Somebody already set up on the server is done here too. */
  async function connected() {
    const setup = await getOnboarding().catch(() => undefined);
    if (setup?.completed) navigate("/");
  }

  async function save() {
    setError(null);
    try {
      await addPdfMakerIfMissing();
      return true;
    } catch (err) {
      setError(describe(err).detail);
      return false;
    }
  }

  const option = (id: "here" | "server", label: string, summary: string) => (
    <Tile
      as="label"
      padding="sm"
      className={`flex cursor-pointer gap-3 ${
        place === id
          ? "border-selected-line bg-selected-row text-accent shadow-[inset_0_0_0_1px_var(--color-selected-line)]"
          : "border-line bg-field! text-ink"
      }`}
    >
      <input
        type="radio"
        name="place"
        className="mt-1"
        checked={place === id}
        onChange={() => setPlace(id)}
      />
      <span>
        <span className="block text-sm font-semibold">{label}</span>
        <span className="mt-1 block text-xs text-ink-muted">{summary}</span>
      </span>
    </Tile>
  );

  return (
    <StepFrame
      title="Where should ResumeTailor work?"
      intro="You can change this later in Settings. Either way, you fill and review forms on this computer."
      nav={nav}
      complete={place === "here"}
      onSave={save}
      error={error}
    >
      <div role="radiogroup" aria-labelledby="step-title" className="grid gap-3 sm:grid-cols-2">
        {option(
          "here",
          "On this computer",
          "Works while the app is open. You choose the AI model: your own key, or a free one.",
        )}
        {option(
          "server",
          "On a server",
          "Work goes on while this computer is off. You need a connection code from whoever runs it.",
        )}
      </div>
      {place === "here" && missing && (
        <p className="text-sm text-ink-2">
          This computer has no Microsoft Word, so the app adds LibreOffice to make your PDFs. It
          downloads {megabytes(missing.download_bytes)} while you go on.
        </p>
      )}
      {place === "server" && <ConnectServer onConnected={connected} />}
    </StepFrame>
  );
}

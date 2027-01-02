import {
  addComponent,
  cancelComponent,
  choosePdfEngine,
  removeComponent,
  type PdfEngine,
} from "../../api";
import { PartProgress } from "../../components/PartProgress";
import { Button, Card, Segmented, SettingRow, StatusChip } from "../../components/ui";
import { isBusy, partOf } from "../../lib/components";
import { useComponents } from "../../lib/useComponents";
import { useConfirm } from "../../state/confirmState";

const NAMES = { word: "Microsoft Word", soffice: "LibreOffice" } as const;

/** What turns resumes into PDFs on this computer, and adding LibreOffice where Word is missing. */
export function PdfMakerCard() {
  const { info, error, acting, act } = useComponents();
  const { confirm } = useConfirm();
  const part = partOf(info, "libreoffice");
  if (!info || (!part && info.pdf.ready)) return null;
  const { pdf } = info;

  async function remove() {
    if (
      await confirm({
        title: "Remove LibreOffice?",
        message: pdf.word
          ? "Word makes your PDFs from then on."
          : "This computer then has nothing that makes PDFs, until you add it again.",
        confirmLabel: "Remove",
        tone: "danger",
      })
    )
      await act(() => removeComponent("libreoffice"));
  }

  return (
    <Card
      title="PDF maker"
      description="Turns your resume into a PDF and checks that it fits the page."
      actions={
        pdf.ready ? (
          <StatusChip tone="done">{NAMES[pdf.engine]}</StatusChip>
        ) : (
          <StatusChip tone="attention">Missing</StatusChip>
        )
      }
    >
      {pdf.word && pdf.libreoffice && !isBusy(part) && (
        <SettingRow label="Use" layout="action">
          <Segmented
            label="PDF maker"
            value={pdf.engine}
            onChange={(id) => void act(() => choosePdfEngine(id as PdfEngine))}
            items={[
              { id: "word", label: "Word" },
              { id: "soffice", label: "LibreOffice" },
            ]}
          />
        </SettingRow>
      )}
      {part && !part.installed && (!pdf.libreoffice || isBusy(part)) && (
        <SettingRow
          label="LibreOffice"
          description={
            pdf.ready
              ? "Free. Add it if Word cannot make PDFs here, for example when its trial has ended."
              : "Free, and needs no administrator password. This computer has neither Word nor LibreOffice."
          }
        >
          <PartProgress
            part={part}
            label="Add LibreOffice"
            primary={!pdf.ready}
            disabled={acting}
            onAdd={() => void act(() => addComponent("libreoffice"))}
            onCancel={() => void act(() => cancelComponent("libreoffice"))}
          />
        </SettingRow>
      )}
      {part?.installed && (
        <SettingRow
          label="LibreOffice"
          layout="action"
          description="Added by ResumeTailor. Uses about 0.6 GB."
        >
          <Button variant="plain" disabled={acting} onClick={() => void remove()}>
            Remove
          </Button>
        </SettingRow>
      )}
      {error && (
        <p role="alert" className="mt-3 text-sm text-danger">
          {error}
        </p>
      )}
    </Card>
  );
}

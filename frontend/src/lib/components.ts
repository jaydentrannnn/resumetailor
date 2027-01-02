import { addComponent, getComponents, type ComponentPart, type ComponentsInfo } from "../api";

export const isBusy = (part?: ComponentPart) =>
  !!part && part.state !== "idle" && part.state !== "error";

export const partOf = (info: ComponentsInfo | undefined, id: string) =>
  info?.parts.find((part) => part.id === id);

/** "373 MB", the way a download page writes it. */
export const megabytes = (bytes: number) => `${Math.round(bytes / 1e6)} MB`;

/** What adding a part is doing now, or "" when it is not. */
export function progressLine(part: ComponentPart): string {
  if (part.state === "downloading")
    return `Downloading: ${Math.round(part.done_bytes / 1e6)} of ${megabytes(part.total_bytes)}`;
  if (part.state === "unpacking")
    return part.id === "libreoffice" ? "Unpacking. This takes about 2 minutes." : "Unpacking.";
  if (part.state === "testing") return "Testing it on this computer.";
  return "";
}

export const percent = (part: ComponentPart) =>
  part.total_bytes ? Math.round((100 * part.done_bytes) / part.total_bytes) : 0;

/** LibreOffice, when this computer has nothing that makes PDFs and the app can add it. */
export function missingPdfMaker(info: ComponentsInfo): ComponentPart | undefined {
  const part = partOf(info, "libreoffice");
  return info.pdf.ready || part?.installed ? undefined : part;
}

/** "Run on this computer" brings what that needs; the download goes on in the background. */
export async function addPdfMakerIfMissing(): Promise<void> {
  const part = missingPdfMaker(await getComponents());
  if (part && !isBusy(part)) await addComponent(part.id);
}

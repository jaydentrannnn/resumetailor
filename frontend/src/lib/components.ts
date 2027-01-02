import type { ComponentPart, ComponentsInfo } from "../api";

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
  if (part.state === "unpacking") return "Unpacking. This takes about 2 minutes.";
  if (part.state === "testing") return "Testing it with a small document.";
  return "";
}

export const percent = (part: ComponentPart) =>
  part.total_bytes ? Math.round((100 * part.done_bytes) / part.total_bytes) : 0;

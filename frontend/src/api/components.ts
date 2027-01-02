import { request } from "./core";

/** A large part this computer can add for itself (`src/resume_tailor/components/`). */
export type ComponentPart = {
  id: string;
  installed: boolean;
  state: "idle" | "downloading" | "unpacking" | "testing" | "error";
  done_bytes: number;
  total_bytes: number;
  error: string;
  download_bytes: number;
};

export type PdfEngine = "word" | "soffice";

export type ComponentsInfo = {
  pdf: { engine: PdfEngine; ready: boolean; word: boolean; libreoffice: boolean };
  parts: ComponentPart[];
};

const path = "/api/components";

export const getComponents = () => request<ComponentsInfo>(path);
export const addComponent = (id: string) =>
  request<ComponentPart>(`${path}/${id}`, { method: "POST" });
export const cancelComponent = (id: string) =>
  request<ComponentPart>(`${path}/${id}/cancel`, { method: "POST" });
export const removeComponent = (id: string) =>
  request<ComponentsInfo>(`${path}/${id}`, { method: "DELETE" });
export const choosePdfEngine = (engine: PdfEngine) =>
  request<ComponentsInfo>(`${path}/pdf-engine`, {
    method: "PUT",
    body: JSON.stringify({ engine }),
  });

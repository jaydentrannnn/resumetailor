/** Resume templates: info, analysis, previews, upload, library, calibration, defaults. */

import { request, templateErrorDetail } from "./core";
import { startAdaptivePoll } from "../lib/adaptivePoll";
import { describe } from "../lib/errors";

export type TemplateFileInfo = {
  exists: boolean;
  path: string;
  size_bytes: number | null;
  modified_at: string | null;
};

export type CalibrationInfo = {
  source: string;
  chars_per_line: number;
  lines_per_page: number;
  stale: boolean;
  message: string | null;
  /** When page fit was last tuned for this PDF engine (ISO); null when never. */
  calibrated_at?: string | null;
};

export type CalibrateResult = {
  ok: boolean;
  log: string;
  warnings: string[];
  calibration: CalibrationInfo;
};

type CalibrationJob =
  | { state: "idle"; id: null }
  | { state: "running"; id: string }
  | { state: "done"; id: string; result: CalibrateResult }
  | { state: "error"; id: string; error: string };

const calibrationPath = "/api/template/calibrate";

async function measurement(job: CalibrationJob): Promise<CalibrateResult> {
  if (job.state === "done") return job.result;
  if (job.state === "error") throw new Error(job.error);
  if (job.state === "idle") throw new Error("Page fit measurement stopped. Try again.");
  return new Promise((resolve, reject) => {
    const poll = startAdaptivePoll(async () => {
      try {
        const next = await request<CalibrationJob>(calibrationPath);
        if (next.id !== job.id) throw new Error("Page fit measurement was interrupted. Try again.");
        if (next.state === "running") return true;
        resolve(measurement(next));
      } catch (error) {
        reject(error);
      }
      poll.stop();
      return false;
    });
  });
}

export async function calibrateTemplate(): Promise<CalibrateResult> {
  return measurement(await request<CalibrationJob>(calibrationPath, { method: "POST" }));
}

/** The current person's page-fit job, including one that is still running after a reload. */
export function calibrationJob(): Promise<CalibrationJob> {
  return request<CalibrationJob>(calibrationPath);
}

/** Wait for a job that is already running, the same way a fresh Tune click does. */
export function followCalibration(job: CalibrationJob): Promise<CalibrateResult> {
  return measurement(job);
}

export type TemplateProfileSummary = {
  exists: boolean;
  schema_version: number | null;
  enabled: Record<string, boolean>;
  warnings: string[];
  contact_separator: string | null;
  /** The active template's editable extra lines; `text` is the line as uploaded. */
  custom_fields: TemplateCustomField[];
};

export type TemplateCustomField = { key: string; label: string; text: string };

export type TemplateInfo = {
  font_warning?: string;
  baseline: TemplateFileInfo;
  tagged: TemplateFileInfo;
  experience_entries: number;
  project_entries: number;
  bullets: number;
  calibration: CalibrationInfo;
  preview_available: boolean;
  profile: TemplateProfileSummary;
  active_library_id: string | null;
  active_label: string | null;
};

export type TemplateBuildResponse = {
  ok: boolean;
  log: string;
  info: TemplateInfo | null;
  snapshot?: TemplateSnapshot | null;
  calibration_job?: CalibrationJob | null;
  calibrationError?: string;
  /** `[old, new]` resume section titles renamed to the template's headings. */
  title_changes?: [string, string][];
};

/** Keep a successful install even when the optional measurement fails. */
async function installed(res: Response): Promise<TemplateBuildResponse> {
  const build = (await res.json()) as TemplateBuildResponse;
  const job = build.calibration_job;
  if (!job) return build;
  try {
    const result = await measurement(job);
    if (build.info) build.info.calibration = result.calibration;
    if (job.state === "running") build.log += "\n\n" + result.log;
    for (const warning of result.warnings) build.log += "\nwarning: " + warning;
  } catch (error) {
    build.calibrationError = describe(error).detail;
    build.log += "\n\n" + build.calibrationError;
  }
  return build;
}

/** The build log with any section-title renames listed first. */
export function buildLogWithTitles(result: TemplateBuildResponse): string | null {
  const changes = result.title_changes ?? [];
  const note = changes.length
    ? `Section titles now match the template: ${changes
        .map(([from, to]) => `“${from}” → “${to}”`)
        .join(", ")}. Edit them on the Resume page.`
    : "";
  return [note, result.log].filter(Boolean).join("\n\n") || null;
}

export type TemplateSnapshot = {
  info: TemplateInfo;
  library: TemplateLibraryResponse;
  defaults: DefaultTemplate[];
  preview_revision: string;
};
export const fetchTemplateSnapshot = () => request<TemplateSnapshot>("/api/template/state");

export type TemplateLibraryEntry = {
  id: string;
  label: string;
  created_at: string;
  source_filename: string | null;
  size_bytes: number | null;
  has_profile: boolean;
  is_active: boolean;
  /** "generic" (movable sections) or "fixed"; null without a profile. */
  section_mode?: string | null;
  /** Switched to movable sections automatically; the fixed layout can be restored. */
  can_revert_fixed?: boolean;
};

export type TemplateLibraryResponse = {
  entries: TemplateLibraryEntry[];
  active_id: string | null;
};

export type TemplateIssue = {
  code: string;
  message: string;
  blocking: boolean;
};

export type TemplateParagraph = {
  id: number;
  text: string;
  is_bullet: boolean;
  is_heading_candidate: boolean;
  has_tab: boolean;
  has_hyperlink: boolean;
  run_count: number;
  preview: string;
};

export type TemplateSection = {
  key: string;
  heading_paragraph_id: number;
  heading_text: string;
  body_start: number;
  body_end: number;
  entry_count: number;
  bullet_count: number;
  confidence: number;
  aliases_matched: string;
};

export type TemplateFieldCandidate = {
  field: string;
  paragraph_id: number;
  start: number;
  end: number;
  confidence: number;
  preview: string;
  section_heading_paragraph_id: number | null;
};

/** A line above the first section that maps to no name/contact field. */
export type TemplateUnmappedLine = {
  paragraph_id: number;
  text: string;
  suggestion: "field" | "static";
  suggested_key: string;
  suggested_label: string;
};

export type TemplateAnalyzeResponse = {
  source_sha256: string;
  paragraphs: TemplateParagraph[];
  sections: TemplateSection[];
  field_candidates: TemplateFieldCandidate[];
  suggested_profile: Record<string, unknown> | null;
  issues: TemplateIssue[];
  unmapped: TemplateUnmappedLine[];
  ready: boolean;
};

/** A heading kind the wizard's remap step can assign, or `null` for "not a section". */
export type TemplateHeadingKind =
  "experience" | "education" | "projects" | "skills" | "list" | null;

export function fetchTemplateInfo(): Promise<TemplateInfo> {
  /** Load baseline/tagged metadata and calibration freshness for the Template tab. */
  return request<TemplateInfo>("/api/template");
}

export function templatePreviewUrl(): string {
  /** URL of the inline PDF for the tagged template filled with the master resume. */
  return "/api/template/preview.pdf";
}

/**
 * Analyze an uploaded baseline without writing under templates/.
 */
export async function analyzeTemplate(
  file: File,
  options?: { convertBullets?: boolean },
): Promise<TemplateAnalyzeResponse> {
  const form = new FormData();
  form.append("file", file);
  if (options?.convertBullets) {
    form.append("convert_bullets", "true");
  }
  const res = await fetch("/api/template/analyze", { method: "POST", body: form });
  if (!res.ok) {
    throw new Error(await templateErrorDetail(res));
  }
  return res.json() as Promise<TemplateAnalyzeResponse>;
}

/**
 * Re-analyze a previously uploaded baseline with specific headings' kinds forced by
 * the user. `overrides` maps a heading paragraph id to a confirmed kind, or `null` to
 * say "this is not a section" — a real server round trip, since reassigning one
 * heading can change entry splitting, field reconciliation, and date detection for
 * the rest of the document, not just that one row.
 */
export async function remapTemplateHeadings(
  sourceSha256: string,
  overrides: Record<number, TemplateHeadingKind>,
): Promise<TemplateAnalyzeResponse> {
  return request<TemplateAnalyzeResponse>("/api/template/analyze/remap", {
    method: "POST",
    body: JSON.stringify({ source_sha256: sourceSha256, overrides }),
  });
}

/**
 * Fetch a PDF of the uploaded (not-yet-installed) baseline, for the wizard's
 * side-by-side comparison. Returns an object URL the caller must revoke when done.
 */
export async function fetchTemplateSourcePreview(sourceSha256: string): Promise<string> {
  const res = await fetch("/api/template/preview/source", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ source_sha256: sourceSha256, overrides: {} }),
  });
  if (!res.ok) {
    throw new Error(await templateErrorDetail(res));
  }
  const blob = await res.blob();
  return URL.createObjectURL(blob);
}

/**
 * Fetch a PDF of the master resume rendered through a staged (not-yet-installed)
 * profile — what installing this exact mapping would produce. Returns an object URL
 * the caller must revoke when done.
 */
export async function fetchTemplateDraftPreview(
  sourceSha256: string,
  profile: Record<string, unknown>,
): Promise<string> {
  const res = await fetch("/api/template/preview/draft", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ source_sha256: sourceSha256, profile }),
  });
  if (!res.ok) {
    throw new Error(await templateErrorDetail(res));
  }
  const blob = await res.blob();
  return URL.createObjectURL(blob);
}

/**
 * Upload a baseline export and rebuild the tagged template.
 *
 * `profile` is required — the server has no hard-coded-heading fallback (retired
 * along with the rest of the legacy build path); confirm one via `analyzeTemplate`
 * (and optionally `remapTemplateHeadings`) first.
 *
 * Uses a bare fetch with FormData — do not set Content-Type, or the browser cannot
 * attach the multipart boundary that FastAPI/python-multipart expects.
 */
export async function uploadTemplate(
  file: File,
  profile: Record<string, unknown>,
  options?: { calibrate?: boolean; label?: string; convertBullets?: boolean; replace?: boolean },
): Promise<TemplateBuildResponse> {
  const form = new FormData();
  form.append("file", file);
  form.append("profile", JSON.stringify(profile));
  if (options?.convertBullets) {
    form.append("convert_bullets", "true");
  }
  if (options?.calibrate) {
    form.append("calibrate", "true");
  }
  if (options?.replace) {
    form.append("replace", "true");
  }
  if (options?.label) {
    form.append("label", options.label);
  }
  const res = await fetch("/api/template", { method: "POST", body: form });
  if (!res.ok) {
    throw new Error(await templateErrorDetail(res));
  }
  return installed(res);
}

/**
 * List named template library entries (seeds Default from live when empty).
 */
export function fetchTemplateLibrary(): Promise<TemplateLibraryResponse> {
  return request<TemplateLibraryResponse>("/api/template/library");
}

/** One built-in starter template (`GET /api/template/defaults`). */
export type DefaultTemplate = {
  name: string;
  label: string;
  description: string;
  /** The design lists Education first; offer to reorder the resume to match. */
  education_first: boolean;
  /** Its saved library entry, when it has been installed before. */
  library_id: string | null;
  is_active: boolean;
};

export async function fetchDefaultTemplates(): Promise<DefaultTemplate[]> {
  const body = await request<{ templates: DefaultTemplate[] }>("/api/template/defaults");
  return body.templates;
}

/** Make a starter template the active one (built and installed like an upload). */
export async function installDefaultTemplate(
  name: string,
  options?: { calibrate?: boolean },
): Promise<TemplateBuildResponse> {
  const qs = options?.calibrate ? "?calibrate=true" : "";
  const res = await fetch(`/api/template/defaults/${encodeURIComponent(name)}/install${qs}`, {
    method: "POST",
  });
  if (!res.ok) {
    throw new Error(await templateErrorDetail(res));
  }
  return installed(res);
}

export function defaultTemplateThumbUrl(name: string): string {
  return `/api/template/defaults/${encodeURIComponent(name)}/thumb.png`;
}

/**
 * Activate a library snapshot into the live template slot.
 */
export async function activateTemplateLibrary(
  entryId: string,
  options?: { calibrate?: boolean },
): Promise<TemplateBuildResponse> {
  const qs = options?.calibrate ? "?calibrate=true" : "";
  const res = await fetch(`/api/template/library/${encodeURIComponent(entryId)}/activate${qs}`, {
    method: "POST",
  });
  if (!res.ok) {
    throw new Error(await templateErrorDetail(res));
  }
  return installed(res);
}

/**
 * Restore the fixed layout a saved template had before it was switched to movable
 * sections, and keep it fixed.
 */
export async function revertTemplateLibraryToFixed(
  entryId: string,
): Promise<TemplateBuildResponse> {
  const res = await fetch(`/api/template/library/${encodeURIComponent(entryId)}/revert-fixed`, {
    method: "POST",
  });
  if (!res.ok) {
    throw new Error(await templateErrorDetail(res));
  }
  return res.json() as Promise<TemplateBuildResponse>;
}

/**
 * Rename a saved template library entry.
 */
export function renameTemplateLibrary(
  entryId: string,
  label: string,
): Promise<TemplateLibraryResponse> {
  return request<TemplateLibraryResponse>(`/api/template/library/${encodeURIComponent(entryId)}`, {
    method: "PATCH",
    body: JSON.stringify({ label }),
  });
}

/**
 * Delete a non-active library entry.
 */
export function deleteTemplateLibrary(entryId: string): Promise<TemplateLibraryResponse> {
  return request<TemplateLibraryResponse>(`/api/template/library/${encodeURIComponent(entryId)}`, {
    method: "DELETE",
  });
}

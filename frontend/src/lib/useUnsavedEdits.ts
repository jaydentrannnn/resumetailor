import { useApplicantProfile } from "../state/applicantProfileState";
import { useEditorState } from "../state/editorState";

/** Connecting or disconnecting reloads every page, so this comes first. */
export const UNSAVED_EDITS = "Save or discard your edits on the Resume and Profile pages first.";

/** The Resume or the Profile page holds edits that are not saved yet. */
export function useUnsavedEdits(): boolean {
  const resume = useEditorState().dirty;
  const details = useApplicantProfile().dirty;
  return resume || details;
}

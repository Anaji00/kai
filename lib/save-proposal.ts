import { notify } from "@/lib/portal-dialog";
import type { FormFillProposal } from "@/lib/portal-form-bus";
import { executeCopilotCrmAction, undoCrmChange } from "@/lib/sidecar-api";

/** Saves a change staff have read, says so, and offers Undo. Throws when it was not saved. */
export async function saveProposal(proposal: FormFillProposal, retreatSlug?: string): Promise<void> {
  const result = await executeCopilotCrmAction({
    form_type: proposal.form_type,
    action_type: proposal.action_type,
    target_id: proposal.target_id,
    steps: proposal.steps,
    sanctuary_slug: retreatSlug,
    fields: proposal.fields || {},
  });
  if (!result.success) throw new Error(result.error || result.summary || "That was not saved");
  const undoId = result.undo_id;
  notify(
    `Saved: ${proposal.steps?.map((step) => step.title).join(", ") || proposal.form_title}`,
    "success",
    undoId ? { label: "Undo", run: () => undoCrmChange(undoId).then(() => "Undone. Everything is as it was before.") } : undefined
  );
}

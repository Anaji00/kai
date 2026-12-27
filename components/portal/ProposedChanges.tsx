import React from "react";
import type { FormFillProposal } from "@/lib/portal-form-bus";

/** Only a change that has not run yet can be saved. Saving one that already ran would apply it twice. */
export const needsApproval = (proposal: FormFillProposal) =>
  !proposal.executed && proposal.requires_approval !== false && proposal.form_type !== "disambiguation";

/** What saving would write, line by line, so nobody approves a change they cannot see. */
export default function ProposedChanges({ steps }: { steps: NonNullable<FormFillProposal["steps"]> }) {
  return (
    <ul className="space-y-2">
      {steps.map((step, i) => (
        <li key={i} className="text-xs text-[#2D3E35]">
          <div className="font-semibold">{step.title}</div>
          {!!step.details?.length && (
            <dl className="mt-0.5 space-y-0.5">
              {step.details.map((line) => (
                <div key={line.label} className="flex gap-1.5">
                  <dt className="shrink-0 text-[#5C6B5E]">{line.label}:</dt>
                  <dd className="min-w-0 break-words">
                    {line.value}
                    {line.replaces && <span className="text-[#5C6B5E]"> (now: {line.replaces})</span>}
                    {line.added_to && <span className="text-[#5C6B5E]"> (added to: {line.added_to})</span>}
                  </dd>
                </div>
              ))}
            </dl>
          )}
        </li>
      ))}
    </ul>
  );
}

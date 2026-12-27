"use client";

import React, { useState } from "react";
import Link from "next/link";
import { ListChecks } from "lucide-react";
import { failureText } from "@/lib/api-error";
import { type CRMNextStep, stageCohortChaserBatch } from "@/lib/sidecar-api";

const FIRST = 5;
const BUTTON =
  "shrink-0 px-3 py-1.5 rounded-lg bg-[#2D3E35] hover:bg-[#1F2C25] text-white text-[11px] font-bold text-center cursor-pointer disabled:opacity-50";

interface StartHereProps {
  steps: CRMNextStep[];
  onInspectGuest: (clientId: string) => void;
  onFinishTask: (taskId: string) => void;
  /** A letter was written, so the list is out of date. */
  onChanged: () => void;
  onNotify: (message: string) => void;
}

/** The most pressing things to do, one line and one button each. */
export default function StartHere({ steps, onInspectGuest, onFinishTask, onChanged, onNotify }: StartHereProps) {
  const [showAll, setShowAll] = useState(false);
  const [writing, setWriting] = useState<string | null>(null);

  const writeLetter = async (step: CRMNextStep) => {
    if (!step.trip_id || !step.sanctuary_slug) return;
    setWriting(step.trip_id);
    try {
      const { staged_count } = await stageCohortChaserBatch(step.sanctuary_slug, {
        milestone: "CUSTOM",
        trip_ids: [step.trip_id],
        filter_missing: step.ask_for,
      });
      onNotify(
        staged_count
          ? `The email to ${step.client_name} is written. Read it under “To approve” before it goes out.`
          : `An email to ${step.client_name} is already waiting under “To approve”.`
      );
      window.dispatchEvent(new Event("drafts-updated"));
      onChanged();
    } catch (err) {
      onNotify(`Notice: ${failureText(err, "The email was not written")}`);
    } finally {
      setWriting(null);
    }
  };

  const button = (step: CRMNextStep) => {
    if (step.kind === "approve") return <Link href="/portal/drafts" className={BUTTON}>Read them</Link>;
    if (step.kind === "inquiry") return <Link href="/portal" className={BUTTON}>Open requests</Link>;
    if (step.kind === "task") {
      return (
        <button type="button" onClick={() => onFinishTask(step.task_id!)} className={BUTTON}>
          Done
        </button>
      );
    }
    if (step.kind === "ask") {
      return (
        <button type="button" disabled={writing !== null} onClick={() => writeLetter(step)} className={BUTTON}>
          {writing === step.trip_id ? "Writing…" : "Write the email"}
        </button>
      );
    }
    return (
      <button type="button" onClick={() => onInspectGuest(step.client_id!)} className={BUTTON}>
        Open guest
      </button>
    );
  };

  return (
    <section aria-label="Start here" className="bg-white rounded-xl border border-[#2D3E35]/30 p-4 space-y-2">
      <h2 className="flex items-center gap-2 font-serif font-bold text-base text-[#2D3E35]">
        <ListChecks className="w-4 h-4 text-[#C07D63]" aria-hidden="true" />
        Start here
      </h2>
      {steps.length === 0 ? (
        <p className="text-xs text-[#5C6B5E]">Nothing is waiting for you right now.</p>
      ) : (
        <ol className="divide-y divide-[#E5DDD0]/70">
          {(showAll ? steps : steps.slice(0, FIRST)).map((step) => (
            <li key={`${step.kind}-${step.task_id || step.trip_id || step.title}`} className="py-2.5 flex items-center justify-between gap-3">
              <div className="min-w-0 text-xs">
                {step.client_id ? (
                  <button type="button" onClick={() => onInspectGuest(step.client_id!)} className="font-semibold text-left text-[#2D3E35] hover:underline cursor-pointer">
                    {step.title}
                  </button>
                ) : (
                  <span className="font-semibold text-[#2D3E35]">{step.title}</span>
                )}
                <div className={step.urgent ? "font-semibold text-rose-800" : "text-[#5C6B5E]"}>{step.why}</div>
              </div>
              {button(step)}
            </li>
          ))}
        </ol>
      )}
      {steps.length > FIRST && (
        <button type="button" onClick={() => setShowAll((all) => !all)} className="text-xs font-semibold underline text-[#2D3E35] cursor-pointer">
          {showAll ? "Show fewer" : `Show ${steps.length - FIRST} more`}
        </button>
      )}
    </section>
  );
}

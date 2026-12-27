"use client";

import React, { useId, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowUp, Loader2, Sparkles, X } from "lucide-react";
import { failureText } from "@/lib/api-error";
import { notify } from "@/lib/portal-dialog";
import { dispatchCrmCommand } from "@/lib/portal-form-bus";
import { type CopilotChatResponse, askKai, executeCopilotCrmAction, undoCrmChange } from "@/lib/sidecar-api";
import ProposedChanges, { needsApproval } from "./ProposedChanges";
import ReplyText from "./ReplyText";

interface AskBoxProps {
  label: string;
  placeholder: string;
  /** Things to press instead of typing. They also show what the box understands. */
  examples: string[];
  /** The guest on screen, so "her flight is AA1234" needs no name. */
  guest?: { id: string; name: string };
  /** The retreat on screen, so "who is missing a flight?" is about this one. */
  retreatSlug?: string;
}

const CHIP =
  "px-2.5 py-1 rounded-full border border-[#E5DDD0] bg-white hover:bg-[#F2ECE4] text-[11px] text-[#2D3E35] text-left cursor-pointer disabled:opacity-50";

/** A line to type in everyday words. It answers, or shows exactly what it would save and waits for Save. */
export default function AskBox({ label, placeholder, examples, guest, retreatSlug }: AskBoxProps) {
  const router = useRouter();
  const inputId = useId();
  const [text, setText] = useState("");
  const [asked, setAsked] = useState("");
  const [reply, setReply] = useState<CopilotChatResponse | null>(null);
  const [busy, setBusy] = useState<"asking" | "saving" | null>(null);
  const [error, setError] = useState<string | null>(null);

  const proposal = reply?.form_fill_proposal;
  const toSave = proposal && needsApproval(proposal) ? proposal : null;

  const clear = () => {
    setReply(null);
    setError(null);
  };

  const ask = async (question: string) => {
    const message = question.trim();
    if (!message || busy) return;
    setBusy("asking");
    clear();
    setAsked(message);
    setText(message);
    try {
      const answer = await askKai(message, { guest, retreatSlug });
      if (answer.form_fill_proposal?.form_type === "crm_ui_command") {
        setText("");
        dispatchCrmCommand(answer.form_fill_proposal.fields || {}, (route) => router.push(route));
        return;
      }
      setReply(answer);
      // A question is answered, so the line is free again. A note stays until it is saved.
      if (!answer.form_fill_proposal) setText("");
      if (answer.form_fill_proposal?.form_type === "staged_draft_review") {
        setText("");
        window.dispatchEvent(new Event("drafts-updated"));
        window.dispatchEvent(new Event("crm-updated"));
      }
    } catch (err) {
      setError(failureText(err, "Kai could not be reached. Your text is still here"));
    } finally {
      setBusy(null);
    }
  };

  const save = async () => {
    if (!toSave || busy) return;
    setBusy("saving");
    setError(null);
    try {
      const result = await executeCopilotCrmAction({
        form_type: toSave.form_type,
        action_type: toSave.action_type,
        target_id: toSave.target_id,
        steps: toSave.steps,
        sanctuary_slug: retreatSlug,
        fields: toSave.fields || {},
      });
      if (!result.success) throw new Error(result.error || result.summary || "That was not saved");
      const undoId = result.undo_id;
      setText("");
      clear();
      notify(
        `Saved: ${toSave.steps?.map((step) => step.title).join(", ") || toSave.form_title}`,
        "success",
        undoId ? { label: "Undo", run: () => undoCrmChange(undoId).then(() => "Undone. Everything is as it was before.") } : undefined
      );
    } catch (err) {
      setError(failureText(err, "That was not saved"));
    } finally {
      setBusy(null);
    }
  };

  return (
    <section aria-label={label} className="rounded-xl border border-[#C07D63]/40 bg-[#FDFBF7] p-3 space-y-2">
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void ask(text);
        }}
      >
        <label htmlFor={inputId} className="flex items-center gap-1.5 text-xs font-semibold text-[#2D3E35] mb-1.5">
          <Sparkles className="w-3.5 h-3.5 text-[#C07D63]" aria-hidden="true" />
          {label}
        </label>
        <div className="flex items-end gap-1.5">
          <textarea
            id={inputId}
            value={text}
            rows={text.length > 70 ? 3 : 1}
            maxLength={2000}
            placeholder={placeholder}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key !== "Enter" || e.shiftKey || e.nativeEvent.isComposing) return;
              e.preventDefault();
              void ask(text);
            }}
            className="flex-1 min-w-0 resize-none placeholder-shown:overflow-hidden placeholder:whitespace-nowrap px-3 py-2 rounded-lg border border-[#E5DDD0] bg-white text-sm text-[#2D3E35] focus:outline-none focus:border-[#2D3E35]"
          />
          <button
            type="submit"
            disabled={!text.trim() || busy !== null}
            aria-label="Send to Kai"
            className="p-2.5 rounded-lg bg-[#2D3E35] hover:bg-[#1F2C25] text-white cursor-pointer disabled:opacity-40"
          >
            {busy === "asking" ? <Loader2 className="w-4 h-4 animate-spin" /> : <ArrowUp className="w-4 h-4" />}
          </button>
        </div>
      </form>

      {!reply && !error && (
        <div className="flex flex-wrap gap-1.5">
          {examples.map((example) => (
            <button key={example} type="button" disabled={busy !== null} onClick={() => ask(example)} className={CHIP}>
              {example}
            </button>
          ))}
        </div>
      )}

      {error && (
        <p role="alert" className="text-xs font-medium text-rose-800">
          {error}
          {/[.!?]$/.test(error) ? "" : "."}
        </p>
      )}

      {reply && (
        <div aria-live="polite" className="rounded-lg border border-[#E5DDD0] bg-white p-3 space-y-2.5 text-xs leading-relaxed text-[#2D3E35]">
          <div className="flex items-start justify-between gap-2">
            <p className="font-semibold text-[#5C6B5E] break-words min-w-0">{toSave ? "This will be saved:" : asked}</p>
            <button type="button" onClick={clear} aria-label="Close the answer" className="p-0.5 rounded text-[#5C6B5E] hover:bg-[#F2ECE4] cursor-pointer">
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
          {toSave ? (
            <>
              {toSave.steps?.length ? <ProposedChanges steps={toSave.steps} /> : <ReplyText text={toSave.summary} />}
              {/* What was left out, or could not be done, comes after the first blank line and the approval hint. */}
              {toSave.steps?.length ? <LeftOut summary={reply.response_text} /> : null}
              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={save}
                  disabled={busy !== null}
                  className="px-3.5 py-1.5 rounded-lg bg-[#2D3E35] hover:bg-[#1F2C25] text-white font-semibold cursor-pointer disabled:opacity-50"
                >
                  {busy === "saving" ? "Saving…" : "Save"}
                </button>
                <button type="button" onClick={clear} className="px-3.5 py-1.5 rounded-lg bg-[#F2ECE4] hover:bg-[#EBE3D8] font-semibold cursor-pointer">
                  Change the text
                </button>
              </div>
            </>
          ) : (
            <ReplyText text={reply.response_text} />
          )}
          {proposal?.form_type === "staged_draft_review" && (
            <Link href="/portal/drafts" className="inline-block font-semibold underline">
              Read it and approve it
            </Link>
          )}
          {proposal?.form_type === "disambiguation" && (
            <div className="flex flex-col gap-1.5">
              {(proposal.disambiguation?.options || []).map((option) => (
                <button
                  key={option.reply_text}
                  type="button"
                  disabled={busy !== null}
                  onClick={() => ask(option.reply_text)}
                  className="text-left px-3 py-2 rounded-lg bg-[#FAF7F2] hover:bg-[#F2ECE4] border border-[#E5DDD0] cursor-pointer disabled:opacity-50"
                >
                  <span className="block font-semibold">{option.label}</span>
                  {option.subtitle && <span className="block text-[11px] text-[#5C6B5E]">{option.subtitle}</span>}
                </button>
              ))}
            </div>
          )}
          {!proposal && (
            <div className="flex flex-wrap gap-1.5">
              {(reply.suggested_followups?.length ? reply.suggested_followups : examples).slice(0, 3).map((next) => (
                <button key={next} type="button" disabled={busy !== null} onClick={() => ask(next)} className={CHIP}>
                  {next}
                </button>
              ))}
            </div>
          )}
        </div>
      )}
    </section>
  );
}

const APPROVAL_HINT = "Nothing is saved until you press **Approve**.";

/** The part of a reply after the list of changes: what Kai did not understand or did not do. */
function LeftOut({ summary }: { summary: string }) {
  const rest = summary.split(APPROVAL_HINT)[1]?.trim();
  return rest ? (
    <div className="p-2 rounded-lg bg-amber-50 border border-amber-200 text-amber-900">
      <ReplyText text={rest} />
    </div>
  ) : null;
}

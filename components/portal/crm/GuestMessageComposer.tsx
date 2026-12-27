"use client";

import React, { useEffect, useState } from "react";
import { MessageSquare, Send, X } from "lucide-react";
import { ApiError, failureText } from "@/lib/api-error";
import { whatsAppLink } from "@/lib/crm-display";
import RewriteButtons from "@/components/portal/RewriteButtons";
import {
  type TripMessageAction,
  type TripMessagePreview,
  approveDraftAction,
  automateCrmTripOutreach,
  previewTripMessage,
  saveDraftForReview,
} from "@/lib/sidecar-api";

type Channel = "email" | "whatsapp";

interface GuestMessageComposerProps {
  tripId: string;
  guestName: string;
  action: TripMessageAction;
  title: string;
  onClose: () => void;
  /** What happened to the message, in words for staff. */
  onDone: (result: string) => void;
}

const FIELD =
  "w-full px-2.5 py-2 rounded-lg border border-[#E5DDD0] bg-white text-xs text-[#2D3E35] focus:outline-none focus:border-[#2D3E35]";
const MAIN_BUTTON =
  "inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#2D3E35] hover:bg-[#1F2C25] text-[#FAF7F2] font-semibold cursor-pointer disabled:opacity-50";

/** Shows a message before anything is saved, so staff can change it and send it, or leave it for review. */
export default function GuestMessageComposer({ tripId, guestName, action, title, onClose, onDone }: GuestMessageComposerProps) {
  const [preview, setPreview] = useState<TripMessagePreview | null>(null);
  const [channel, setChannel] = useState<Channel>("email");
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [busy, setBusy] = useState<"send" | "save" | null>(null);
  const [error, setError] = useState<string | null>(null);
  // Set once the message is in the review queue. A second try then changes and sends that one, never a copy of it.
  const [draftId, setDraftId] = useState<number | null>(null);

  useEffect(() => {
    let open = true;
    previewTripMessage(tripId, action)
      .then((loaded) => {
        if (!open) return;
        setPreview(loaded);
        setSubject(loaded.subject);
        setBody(loaded.body);
        setChannel(loaded.email || !loaded.phone ? "email" : "whatsapp");
      })
      .catch((err) => open && setError(failureText(err, "The message could not be loaded.")));
    return () => {
      open = false;
    };
  }, [tripId, action]);

  const forGuest = preview?.audience === "guest";
  const isEmail = channel === "email";
  const recipient = isEmail ? preview?.email : preview?.phone;
  const isLive = isEmail ? preview?.email_is_live : preview?.whatsapp_is_live;
  const whatsApp = !isEmail && preview?.phone ? whatsAppLink(preview.phone, body) : null;
  const content = isEmail && forGuest ? `Subject: ${subject.trim()}\n\n${body.trim()}` : body.trim();
  const canSave = Boolean(preview) && body.trim() !== "" && (!isEmail || subject.trim() !== "") && busy === null;

  /** Puts the message in the review queue, or updates it there, and returns its id. */
  const stage = async (): Promise<number> => {
    if (draftId !== null) {
      await saveDraftForReview(draftId, content);
      return draftId;
    }
    const saved = await automateCrmTripOutreach(tripId, action, { channel, subject: subject.trim(), body: body.trim() });
    setDraftId(saved.draft_id);
    window.dispatchEvent(new Event("drafts-updated"));
    return saved.draft_id;
  };

  const handleSave = async () => {
    setBusy("save");
    setError(null);
    try {
      await stage();
      onDone(`The message for ${guestName} is waiting in the review queue. Nothing has been sent.`);
    } catch (err) {
      setError(failureText(err, "The message was not saved."));
      setBusy(null);
    }
  };

  const handleSend = async () => {
    setBusy("send");
    setError(null);
    let staged = draftId;
    try {
      staged = await stage();
      const res = await approveDraftAction(staged);
      window.dispatchEvent(new Event("drafts-updated"));
      onDone(String(res.dispatch_result?.action_taken || `Sent to ${recipient}`));
    } catch (err) {
      const reason = failureText(err, "The message was not sent.");
      // Without an answer from the server it may have gone out, so staff check before trying again.
      const unsure = staged !== null && !(err instanceof ApiError);
      setError(
        unsure
          ? `${reason} The message may have been sent. Check the review queue before you try again.`
          : staged === null
            ? reason
            : `${reason} The message is kept in the review queue.`
      );
      setBusy(null);
    }
  };

  return (
    <div className="mt-2 p-3 rounded-xl bg-[#FAF7F2] border border-[#E5DDD0] space-y-2.5 text-xs">
      <div className="flex items-center justify-between gap-2">
        <span className="font-serif font-bold text-sm text-[#2D3E35]">{title}</span>
        <button type="button" onClick={onClose} aria-label="Close the message" className="text-[#5C6B5E] hover:text-[#2D3E35] cursor-pointer">
          <X className="w-4 h-4" />
        </button>
      </div>

      {!preview && !error && <p className="text-[#5C6B5E]">Loading the message…</p>}

      {preview && (
        <>
          {forGuest && (
            <div role="group" aria-label="Send by" className="flex gap-1.5">
              {(["email", "whatsapp"] as const).map((option) => (
                <button
                  key={option}
                  type="button"
                  aria-pressed={channel === option}
                  // Once it is in the queue, its channel is fixed.
                  disabled={draftId !== null || !(option === "email" ? preview.email : preview.phone)}
                  onClick={() => setChannel(option)}
                  className={`px-2.5 py-1 rounded-md border font-semibold cursor-pointer disabled:opacity-40 disabled:cursor-default ${
                    channel === option ? "bg-[#2D3E35] text-[#FAF7F2] border-[#2D3E35]" : "bg-white text-[#2D3E35] border-[#E5DDD0]"
                  }`}
                >
                  {option === "email" ? "Email" : "WhatsApp"}
                </button>
              ))}
            </div>
          )}
          <p className="text-[#5C6B5E]">
            {recipient ? (
              <>
                To: <strong className="text-[#2D3E35]">{forGuest ? `${guestName}, ${recipient}` : `Grand Travel air desk, ${recipient}`}</strong>
              </>
            ) : forGuest ? (
              `${guestName} has no real email address or phone number on file, so this can only be saved for later.`
            ) : (
              "No address is set for the air desk, so this can only be saved for later."
            )}
          </p>
          {isEmail && forGuest && (
            <input type="text" aria-label="Subject" value={subject} onChange={(e) => setSubject(e.target.value)} className={`${FIELD} font-semibold`} />
          )}
          <textarea aria-label="Message" rows={12} value={body} onChange={(e) => setBody(e.target.value)} className={`${FIELD} leading-relaxed`} />
          {forGuest && <RewriteButtons text={body} onChange={setBody} />}
        </>
      )}

      {error && (
        <p role="alert" className="text-rose-800 font-medium">
          {error}
        </p>
      )}

      {preview && (
        <div className="flex flex-wrap items-center gap-2">
          {recipient && isLive && (
            <button type="button" disabled={!canSave} onClick={handleSend} className={MAIN_BUTTON}>
              <Send className="w-3.5 h-3.5" />
              {busy === "send" ? "Sending…" : "Approve and send now"}
            </button>
          )}
          {whatsApp && !isLive && (
            <a href={whatsApp} target="_blank" rel="noopener noreferrer" className={MAIN_BUTTON}>
              <MessageSquare className="w-3.5 h-3.5" />
              Open in WhatsApp
            </a>
          )}
          <button
            type="button"
            disabled={!canSave}
            onClick={handleSave}
            className="px-3 py-1.5 rounded-lg bg-white border border-[#E5DDD0] text-[#2D3E35] font-semibold cursor-pointer disabled:opacity-50"
          >
            {busy === "save" ? "Saving…" : "Save to review queue"}
          </button>
          {recipient && !isLive && (
            <span className="text-[11px] text-[#5C6B5E]">
              {isEmail ? "Sending email from Kai is switched off." : "Kai can't send WhatsApp itself yet, so this opens your own WhatsApp with the text filled in."}
            </span>
          )}
        </div>
      )}
    </div>
  );
}

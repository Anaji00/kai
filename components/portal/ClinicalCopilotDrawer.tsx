"use client";

import React, { useState, useRef, useEffect, useCallback } from "react";
import { useRouter } from "next/navigation";
import {
  Sparkles,
  X,
  ArrowUp,
  Check,
  Copy,
  RefreshCw,
  Mic,
  MicOff,
  CheckCircle2,
  AlertCircle,
  SquarePen,
} from "lucide-react";
import {
  chatWithCopilotStream,
  executeCopilotCrmAction,
  transcribeCopilotVoice,
} from "@/lib/sidecar-api";
import { dispatchCrmCommand, FormFillProposal } from "@/lib/portal-form-bus";

export type CopilotMode =
  | "omniscient"
  | "executive_finance"
  | "travel_logistics"
  | "b2b_sales"
  | "chef_hospitality"
  | "clinical_safety"
  | "spreadsheet_crm"
  | "wellness_safety"
  | "itinerary_curation"
  | "concierge_prep"
  | "studio_ops"
  | "consult_prep"
  | "travel_concierge";

export type CopilotViewSize = "widget" | "sidebar" | "fullscreen";

interface ClinicalCopilotDrawerProps {
  isOpen: boolean;
  onClose: () => void;
  guestContext?: Record<string, unknown>;
  initialQuery?: string;
  initialMode?: CopilotMode;
}

interface MessageItem {
  id: string;
  sender: "user" | "copilot";
  text: string;
  citations?: string[];
  suggested_followups?: string[];
  form_fill_proposal?: FormFillProposal | null;
  proposalApplied?: boolean;
  proposalResult?: string;
  isError?: boolean;
  retryPrompt?: string;
}

function renderFormattedText(text: string): React.ReactNode {
  const lines = text.split("\n");
  return lines.map((line, i) => {
    const trimmed = line.trim();
    if (!trimmed) return <div key={i} className="h-2" />;
    const parts = line.split(/(\*\*[^*]+\*\*)/g).map((seg, j) => {
      if (seg.startsWith("**") && seg.endsWith("**")) {
        return (
          <strong key={j} className="font-semibold text-[#2D3E35]">
            {seg.slice(2, -2)}
          </strong>
        );
      }
      return seg;
    });
    if (trimmed.startsWith("- ") || trimmed.startsWith("• ")) {
      return (
        <div key={i} className="flex gap-2 pl-1">
          <span className="text-[#C07D63] shrink-0">&bull;</span>
          <span>{parts.map((p, idx) => (typeof p === "string" && idx === 0 ? p.replace(/^[-•]\s*/, "") : p))}</span>
        </div>
      );
    }
    return <p key={i}>{parts}</p>;
  });
}

const plain = (text: string) => text.replace(/[*\s]+/g, " ").trim();

/** Only a change that has not run yet gets an Approve button. Approving one that already ran would apply it twice. */
const needsApproval = (proposal: FormFillProposal) =>
  !proposal.executed && proposal.requires_approval !== false && proposal.form_type !== "disambiguation";

export default function ClinicalCopilotDrawer({
  isOpen,
  onClose,
  guestContext,
  initialQuery,
  initialMode = "omniscient",
}: ClinicalCopilotDrawerProps) {
  const router = useRouter();
  const [messages, setMessages] = useState<MessageItem[]>([]);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [applyingId, setApplyingId] = useState<string | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [recording, setRecording] = useState(false);
  const [transcribing, setTranscribing] = useState(false);

  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const scrollRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const initialQueryHandledRef = useRef<string | null>(null);

  const activeGuestName =
    (typeof guestContext?.name === "string" && guestContext.name) ||
    (typeof guestContext?.active_guest_name === "string" && guestContext.active_guest_name) ||
    (typeof guestContext?.client_name === "string" && guestContext.client_name) ||
    null;

  const activeSanctuarySlug =
    (typeof guestContext?.sanctuary_slug === "string" && guestContext.sanctuary_slug) || undefined;

  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [messages, sending]);

  useEffect(() => {
    if (isOpen) {
      setTimeout(() => inputRef.current?.focus(), 80);
    }
  }, [isOpen]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && isOpen) onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [isOpen, onClose]);

  const sendPrompt = useCallback(
    async (rawText: string) => {
      const trimmed = rawText.trim();
      if (!trimmed || sending) return;

      const userMsg: MessageItem = {
        id: `u_${Date.now()}`,
        sender: "user",
        text: trimmed,
      };
      const botId = `b_${Date.now() + 1}`;
      const history = messages
        .filter((m) => !m.isError)
        .slice(-8)
        .map((m) => ({
          role: m.sender === "user" ? "user" : "assistant",
          content: m.text,
        }));

      setMessages((prev) => [
        ...prev,
        userMsg,
        { id: botId, sender: "copilot", text: "" },
      ]);
      setInput("");
      setSending(true);

      try {
        await chatWithCopilotStream(
          trimmed,
          initialMode || "omniscient",
          guestContext,
          activeSanctuarySlug,
          typeof window !== "undefined" ? window.location.pathname : "/portal/crm",
          history,
          {
            onMeta: (meta) => {
              const proposal = meta.form_fill_proposal;
              if (proposal?.form_type === "crm_ui_command") {
                dispatchCrmCommand(proposal.fields || {}, (route) => router.push(route));
                onClose();
              }
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === botId
                    ? {
                        ...m,
                        citations: meta.citations,
                        suggested_followups: meta.suggested_followups,
                        form_fill_proposal: meta.form_fill_proposal || null,
                      }
                    : m
                )
              );
            },
            onToken: (token) => {
              setMessages((prev) =>
                prev.map((m) => (m.id === botId ? { ...m, text: m.text + token } : m))
              );
            },
            onError: (errMsg) => {
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === botId
                    ? {
                        ...m,
                        text: errMsg?.message || "The assistant could not complete that request.",
                        isError: true,
                        retryPrompt: trimmed,
                      }
                    : m
                )
              );
            },
          },
          false
        );
      } catch (err) {
        const msg = err instanceof Error ? err.message : "Could not reach the KAI Assistant right now.";
        setMessages((prev) =>
          prev.map((m) =>
            m.id === botId
              ? {
                  ...m,
                  text: msg,
                  isError: true,
                  retryPrompt: trimmed,
                }
              : m
          )
        );
      } finally {
        setSending(false);
      }
    },
    [sending, messages, initialMode, guestContext, activeSanctuarySlug, router, onClose]
  );

  useEffect(() => {
    if (isOpen && initialQuery && initialQuery !== initialQueryHandledRef.current) {
      initialQueryHandledRef.current = initialQuery;
      sendPrompt(initialQuery);
    }
    if (!isOpen) {
      initialQueryHandledRef.current = null;
    }
  }, [isOpen, initialQuery, sendPrompt]);

  const handleApplyProposal = async (msg: MessageItem) => {
    const proposal = msg.form_fill_proposal;
    if (!proposal || applyingId) return;
    setApplyingId(msg.id);
    try {
      const res = await executeCopilotCrmAction({
        form_type: proposal.form_type,
        action_type: proposal.action_type,
        target_id: proposal.target_id,
        steps: proposal.steps,
        sanctuary_slug: activeSanctuarySlug,
        fields: (proposal.fields || proposal.payload || {}) as Record<string, unknown>,
      });
      if (res && res.success === false) {
        throw new Error(res.error || res.summary || "Could not apply suggested change.");
      }
      setMessages((prev) =>
        prev.map((m) => (m.id === msg.id ? { ...m, proposalApplied: true, proposalResult: res.summary } : m))
      );
    } catch (err) {
      setMessages((prev) => [
        ...prev,
        {
          id: `err_${Date.now()}`,
          sender: "copilot",
          text: err instanceof Error ? err.message : "Could not apply that change to the CRM.",
          isError: true,
        },
      ]);
    } finally {
      setApplyingId(null);
    }
  };

  const toggleVoiceDictation = async () => {
    if (recording && mediaRecorderRef.current) {
      mediaRecorderRef.current.stop();
      setRecording(false);
      return;
    }
    if (typeof navigator === "undefined" || !navigator.mediaDevices?.getUserMedia) return;
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const recorder = new MediaRecorder(stream);
      chunksRef.current = [];
      recorder.ondataavailable = (e) => {
        if (e.data.size > 0) chunksRef.current.push(e.data);
      };
      recorder.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        const blob = new Blob(chunksRef.current, { type: "audio/webm" });
        if (blob.size < 100) return;
        setTranscribing(true);
        try {
          const res = await transcribeCopilotVoice(blob);
          const transcript = res.normalized_transcript || res.raw_transcript || "";
          if (transcript.trim()) {
            setInput((prev) => (prev ? `${prev} ${transcript.trim()}` : transcript.trim()));
          }
        } catch {
          // Silently recover so user can keep typing
        } finally {
          setTranscribing(false);
        }
      };
      mediaRecorderRef.current = recorder;
      recorder.start();
      setRecording(true);
    } catch {
      setRecording(false);
    }
  };

  const copyMessage = (id: string, text: string) => {
    navigator.clipboard?.writeText(text).catch(() => {});
    setCopiedId(id);
    setTimeout(() => setCopiedId(null), 1800);
  };

  if (!isOpen) return null;

  const starterPrompts = activeGuestName
    ? [
        `Draft a warm pre-arrival email for ${activeGuestName}`,
        `Summarize ${activeGuestName}'s dietary, health, and flight details`,
        `Check ${activeGuestName}'s balance and any missing items`,
      ]
    : [
        "Which guests still have an open balance or unsigned waiver?",
        "Summarize current retreat capacity and open spots",
        "Draft a welcoming pre-arrival message for upcoming guests",
      ];

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-[#1F2C25]/35 backdrop-blur-[2px]"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <aside className="w-full max-w-md h-full bg-[#FAF7F2] border-l border-[#E5DDD0] shadow-2xl flex flex-col text-[#2D3E35]">
        {/* Header */}
        <div className="px-5 py-3.5 bg-white border-b border-[#E5DDD0] flex items-center justify-between">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="w-8 h-8 rounded-full bg-[#2D3E35] text-[#FAF7F2] flex items-center justify-center shrink-0">
              <Sparkles className="w-4 h-4 text-[#D9967E]" />
            </div>
            <div className="min-w-0">
              <h2 className="font-serif text-base font-bold text-[#2D3E35] leading-tight truncate">
                KAI Advisor Assistant
              </h2>
              <p className="text-[11px] text-[#5C6B5E] truncate">
                {activeGuestName ? `Focused on ${activeGuestName}` : "Live CRM & guest concierge helper"}
              </p>
            </div>
          </div>

          <div className="flex items-center gap-1">
            {messages.length > 0 && (
              <button
                type="button"
                onClick={() => setMessages([])}
                title="Start new conversation"
                className="p-1.5 rounded-lg text-[#5C6B5E] hover:text-[#2D3E35] hover:bg-[#F2ECE4] transition-colors cursor-pointer"
              >
                <SquarePen className="w-4 h-4" />
              </button>
            )}
            <button
              type="button"
              onClick={onClose}
              aria-label="Close assistant"
              className="p-1.5 rounded-lg text-[#5C6B5E] hover:text-[#2D3E35] hover:bg-[#F2ECE4] transition-colors cursor-pointer"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        {/* Message Feed */}
        <div ref={scrollRef} className="flex-1 overflow-y-auto px-4 py-4 space-y-3.5">
          {messages.length === 0 ? (
            <div className="space-y-4 pt-4">
              <div className="p-4 rounded-xl bg-white border border-[#E5DDD0] space-y-1.5">
                <p className="font-serif text-sm font-bold text-[#2D3E35]">
                  How can I help today?
                </p>
                <p className="text-xs text-[#5C6B5E] leading-relaxed">
                  Ask in plain English to look up guest details, check balances or missing waivers, or draft a guest message. Nothing sends or saves without your approval.
                </p>
              </div>

              <div className="space-y-2">
                <span className="text-[11px] font-semibold text-[#5C6B5E] px-1">
                  Quick questions
                </span>
                {starterPrompts.map((prompt) => (
                  <button
                    key={prompt}
                    type="button"
                    onClick={() => sendPrompt(prompt)}
                    className="w-full text-left px-3.5 py-2.5 rounded-xl bg-white hover:bg-[#F2ECE4]/80 border border-[#E5DDD0] text-xs font-medium text-[#2D3E35] transition-colors cursor-pointer"
                  >
                    {prompt}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            messages.map((m) => (
              <div
                key={m.id}
                className={`flex flex-col ${m.sender === "user" ? "items-end" : "items-start"}`}
              >
                <div
                  className={`max-w-[90%] rounded-2xl px-3.5 py-2.5 text-xs leading-relaxed space-y-1.5 ${
                    m.sender === "user"
                      ? "bg-[#2D3E35] text-[#FAF7F2] rounded-br-sm"
                      : m.isError
                      ? "bg-rose-50 text-rose-900 border border-rose-200 rounded-bl-sm"
                      : "bg-white text-[#2D3E35] border border-[#E5DDD0] rounded-bl-sm shadow-2xs"
                  }`}
                >
                  {m.isError && (
                    <div className="flex items-center gap-1.5 font-semibold text-rose-800">
                      <AlertCircle className="w-3.5 h-3.5 shrink-0" />
                      <span>Could not complete request</span>
                    </div>
                  )}

                  {m.text ? (
                    <div className="space-y-1">
                      {m.sender === "user" ? m.text : renderFormattedText(m.text)}
                    </div>
                  ) : (
                    <div className="flex items-center gap-2 text-[#5C6B5E]">
                      <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                      <span>Checking live CRM records…</span>
                    </div>
                  )}

                  {m.isError && m.retryPrompt && (
                    <button
                      type="button"
                      onClick={() => sendPrompt(m.retryPrompt!)}
                      className="mt-1 inline-flex items-center gap-1 px-2.5 py-1 rounded-md bg-white border border-rose-300 text-[11px] font-semibold text-rose-900 hover:bg-rose-100 cursor-pointer"
                    >
                      <RefreshCw className="w-3 h-3" />
                      <span>Try again</span>
                    </button>
                  )}

                  {/* Preview-then-Approve Card for Suggested CRM Changes */}
                  {m.form_fill_proposal?.form_type === "disambiguation" && !m.isError && (
                    <div className="mt-2 flex flex-col gap-1.5">
                      {(m.form_fill_proposal.disambiguation?.options || []).map((option) => (
                        <button
                          key={option.reply_text}
                          type="button"
                          disabled={sending}
                          onClick={() => sendPrompt(option.reply_text)}
                          className="w-full text-left px-3 py-2 rounded-lg bg-[#FAF7F2] hover:bg-[#F2ECE4] border border-[#E5DDD0] cursor-pointer disabled:opacity-50"
                        >
                          <span className="block font-semibold text-[#2D3E35]">{option.label}</span>
                          {option.subtitle && <span className="block text-[11px] text-[#5C6B5E]">{option.subtitle}</span>}
                        </button>
                      ))}
                    </div>
                  )}

                  {m.form_fill_proposal && needsApproval(m.form_fill_proposal) && !m.isError && (
                    <div className="mt-2 p-3 rounded-xl bg-[#FAF7F2] border border-[#E5DDD0] space-y-2">
                      <div className="font-semibold text-[#2D3E35]">
                        {m.form_fill_proposal.form_title || "Suggested CRM Update"}
                      </div>
                      {m.form_fill_proposal.summary && !plain(m.text).includes(plain(m.form_fill_proposal.summary)) && (
                        <div className="text-[11px] text-[#5C6B5E]">{renderFormattedText(m.form_fill_proposal.summary)}</div>
                      )}
                      {m.proposalApplied ? (
                        <div role="status" className="flex items-start gap-1.5 text-[11px] text-emerald-800">
                          <CheckCircle2 className="w-3.5 h-3.5 shrink-0 mt-0.5" />
                          <div>{renderFormattedText(m.proposalResult || "Saved to the CRM.")}</div>
                        </div>
                      ) : (
                        <button
                          type="button"
                          disabled={applyingId === m.id}
                          onClick={() => handleApplyProposal(m)}
                          className="px-3 py-1.5 rounded-lg bg-[#2D3E35] hover:bg-[#1F2C25] text-[#FAF7F2] text-[11px] font-semibold cursor-pointer disabled:opacity-50"
                        >
                          {applyingId === m.id ? "Saving…" : "Approve & Save Change"}
                        </button>
                      )}
                    </div>
                  )}

                  {m.sender === "copilot" && m.text && !m.isError && (
                    <div className="pt-1 flex items-center justify-end gap-2 border-t border-[#E5DDD0]/60">
                      <button
                        type="button"
                        onClick={() => copyMessage(m.id, m.text)}
                        className="inline-flex items-center gap-1 text-[10px] text-[#5C6B5E] hover:text-[#2D3E35] cursor-pointer"
                      >
                        {copiedId === m.id ? (
                          <>
                            <Check className="w-3 h-3 text-emerald-700" />
                            <span>Copied</span>
                          </>
                        ) : (
                          <>
                            <Copy className="w-3 h-3" />
                            <span>Copy</span>
                          </>
                        )}
                      </button>
                    </div>
                  )}
                </div>

                {m.sender === "copilot" && m.suggested_followups && m.suggested_followups.length > 0 && (
                  <div className="mt-1.5 flex flex-wrap gap-1.5 max-w-[90%]">
                    {m.suggested_followups.slice(0, 2).map((q) => (
                      <button
                        key={q}
                        type="button"
                        onClick={() => sendPrompt(q)}
                        className="px-2.5 py-1 rounded-full bg-white hover:bg-[#F2ECE4] border border-[#E5DDD0] text-[11px] text-[#5C6B5E] hover:text-[#2D3E35] transition-colors cursor-pointer"
                      >
                        {q}
                      </button>
                    ))}
                  </div>
                )}
              </div>
            ))
          )}
        </div>

        {/* Input Composer */}
        <form
          onSubmit={(e) => {
            e.preventDefault();
            sendPrompt(input);
          }}
          className="p-3.5 bg-white border-t border-[#E5DDD0]"
        >
          <div className="flex items-end gap-2 rounded-xl border border-[#E5DDD0] bg-[#FAF7F2] px-3 py-2 focus-within:border-[#2D3E35] focus-within:bg-white transition-colors">
            <textarea
              ref={inputRef}
              rows={1}
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  sendPrompt(input);
                }
              }}
              placeholder={
                transcribing
                  ? "Transcribing voice note…"
                  : activeGuestName
                  ? `Ask about ${activeGuestName}…`
                  : "Ask a question or draft a guest message…"
              }
              className="flex-1 bg-transparent text-xs text-[#2D3E35] placeholder:text-[#5C6B5E]/70 focus:outline-none resize-none max-h-28 py-1"
            />
            <button
              type="button"
              onClick={toggleVoiceDictation}
              title={recording ? "Stop dictation" : "Dictate message"}
              className={`p-1.5 rounded-lg transition-colors cursor-pointer ${
                recording
                  ? "bg-rose-600 text-white"
                  : "text-[#5C6B5E] hover:text-[#2D3E35] hover:bg-[#F2ECE4]"
              }`}
            >
              {recording ? <MicOff className="w-4 h-4" /> : <Mic className="w-4 h-4" />}
            </button>
            <button
              type="submit"
              disabled={sending || !input.trim()}
              aria-label="Send message"
              className="p-1.5 rounded-lg bg-[#2D3E35] hover:bg-[#1F2C25] text-[#FAF7F2] disabled:opacity-40 transition-colors cursor-pointer"
            >
              <ArrowUp className="w-4 h-4" />
            </button>
          </div>
        </form>
      </aside>
    </div>
  );
}

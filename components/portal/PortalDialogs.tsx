"use client";

import React, { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { AlertTriangle, CheckCircle2, X } from "lucide-react";
import { failureText } from "@/lib/api-error";
import {
  NO_DIALOGS,
  dismissNotice,
  notify,
  readDialogs,
  subscribeToDialogs,
  type Notice,
  type PendingQuestion,
} from "@/lib/portal-dialog";

const SUCCESS_SHOWN_MS = 6000;
// Long enough to read the message, see the mistake and press Undo.
const WITH_ACTION_SHOWN_MS = 15000;

function NoticeCard({ notice }: { notice: Notice }) {
  const isError = notice.tone === "error";
  useEffect(() => {
    // A failure stays until it is dismissed: a few seconds is easy to miss.
    if (isError) return;
    const timer = setTimeout(() => dismissNotice(notice.id), notice.action ? WITH_ACTION_SHOWN_MS : SUCCESS_SHOWN_MS);
    return () => clearTimeout(timer);
  }, [notice.id, notice.action, isError]);

  const runAction = async () => {
    dismissNotice(notice.id);
    try {
      const result = await notice.action?.run();
      if (result) notify(result);
    } catch (err) {
      notify(failureText(err, "That did not work"), "error");
    }
  };

  return (
    <div
      role={isError ? "alert" : "status"}
      className={`pointer-events-auto flex items-start gap-2.5 rounded-xl border bg-white px-4 py-3 text-xs text-[#2D3E35] shadow-xl animate-in fade-in slide-in-from-bottom-2 ${
        isError ? "border-rose-300" : "border-[#E5DDD0]"
      }`}
    >
      {isError ? (
        <AlertTriangle className="w-4 h-4 text-rose-700 shrink-0" aria-hidden="true" />
      ) : (
        <CheckCircle2 className="w-4 h-4 text-emerald-700 shrink-0" aria-hidden="true" />
      )}
      <span className="flex-1 min-w-0 font-medium leading-relaxed whitespace-pre-line break-words">{notice.message}</span>
      {notice.action && (
        <button type="button" onClick={runAction} className="shrink-0 px-2 py-0.5 rounded-md font-bold underline hover:bg-[#F2ECE4] cursor-pointer">
          {notice.action.label}
        </button>
      )}
      <button
        type="button"
        onClick={() => dismissNotice(notice.id)}
        aria-label="Dismiss message"
        className="p-0.5 rounded text-[#5C6B5E] hover:text-[#2D3E35] hover:bg-[#F2ECE4] cursor-pointer"
      >
        <X className="w-3.5 h-3.5" />
      </button>
    </div>
  );
}

function QuestionDialog({ question }: { question: PendingQuestion }) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [text, setText] = useState(question.input?.value || "");
  const { input } = question;
  const needsText = Boolean(input && !input.readOnly && !text.trim());

  useEffect(() => {
    const dialog = dialogRef.current;
    if (dialog && !dialog.open) dialog.showModal();
    // The windows underneath close on Escape too. This key press belongs to the question only.
    const keepEscape = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      event.stopPropagation();
      question.answer(null);
    };
    window.addEventListener("keydown", keepEscape, true);
    return () => window.removeEventListener("keydown", keepEscape, true);
  }, [question]);

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby="portal-question-title"
      aria-describedby={question.body ? "portal-question-body" : undefined}
      onCancel={(event) => {
        event.preventDefault();
        question.answer(null);
      }}
      onClick={(event) => {
        if (event.target === event.currentTarget) question.answer(null);
      }}
      className="m-auto w-[calc(100%-2rem)] max-w-md rounded-2xl border border-[#E5DDD0] bg-[#FAF7F2] p-0 text-[#2D3E35] shadow-2xl backdrop:bg-[#1F2C25]/45"
    >
      <form
        onSubmit={(event) => {
          event.preventDefault();
          if (!needsText) question.answer(text);
        }}
        className="p-5 space-y-3.5 text-xs"
      >
        <h2 id="portal-question-title" className="font-serif text-base font-bold leading-snug">
          {question.title}
        </h2>
        {question.body && (
          <p id="portal-question-body" className="text-[#5C6B5E] leading-relaxed whitespace-pre-line break-words">
            {question.body}
          </p>
        )}
        {input && (
          <label className="block">
            <span className="block text-[11px] font-semibold text-[#5C6B5E] mb-1">{input.label}</span>
            <input
              type="text"
              autoFocus
              value={text}
              readOnly={input.readOnly}
              placeholder={input.placeholder}
              onChange={(event) => setText(event.target.value)}
              onFocus={(event) => input.readOnly && event.currentTarget.select()}
              className="w-full px-3 py-2 rounded-lg bg-white border border-[#E5DDD0] focus:outline-none focus:border-[#2D3E35]"
            />
          </label>
        )}
        <div className="flex items-center justify-end gap-2 pt-1">
          <button
            type="button"
            autoFocus={question.danger && !input}
            onClick={() => question.answer(null)}
            className="px-3.5 py-2 rounded-lg bg-[#F2ECE4] hover:bg-[#EBE3D8] font-semibold cursor-pointer"
          >
            {input?.readOnly ? "Close" : "Cancel"}
          </button>
          {!input?.readOnly && (
            <button
              type="submit"
              autoFocus={!question.danger && !input}
              disabled={needsText}
              className={`px-3.5 py-2 rounded-lg font-semibold text-white cursor-pointer disabled:opacity-50 ${
                question.danger ? "bg-rose-700 hover:bg-rose-800" : "bg-[#2D3E35] hover:bg-[#1F2C25]"
              }`}
            >
              {question.confirmLabel}
            </button>
          )}
        </div>
      </form>
    </dialog>
  );
}

/** The one place that shows Kai's messages and questions. See lib/portal-dialog. */
export default function PortalDialogs() {
  const { notices, questions } = useSyncExternalStore(subscribeToDialogs, readDialogs, () => NO_DIALOGS);
  const question = questions[0];
  return (
    <>
      <div className="fixed bottom-20 right-4 left-4 sm:left-auto sm:w-96 z-[80] flex flex-col gap-2 pointer-events-none">
        {notices.map((notice) => (
          <NoticeCard key={notice.id} notice={notice} />
        ))}
      </div>
      {question && <QuestionDialog key={question.id} question={question} />}
    </>
  );
}

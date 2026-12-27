"use client";

import React, { useEffect, useState } from "react";
import { failureText } from "@/lib/api-error";
import { notify } from "@/lib/portal-dialog";
import { type RewriteStyle, isAiConnected, rewriteMessage } from "@/lib/sidecar-api";

const STYLES: Array<{ id: RewriteStyle; label: string }> = [
  { id: "warmer", label: "Warmer" },
  { id: "shorter", label: "Shorter" },
  { id: "simpler", label: "Simpler" },
];

/** Rewords a message in the editor. Hidden while the AI service is not connected. Nothing is saved or sent. */
export default function RewriteButtons({ text, onChange }: { text: string; onChange: (text: string) => void }) {
  const [connected, setConnected] = useState(false);
  const [busy, setBusy] = useState<RewriteStyle | null>(null);

  useEffect(() => {
    let open = true;
    void isAiConnected().then((is) => open && setConnected(is));
    return () => {
      open = false;
    };
  }, []);

  if (!connected) return null;

  const rewrite = async (style: RewriteStyle) => {
    setBusy(style);
    try {
      const before = text;
      onChange(await rewriteMessage(text, style));
      notify("Rewritten. Read it before you send it.", "success", { label: "Undo", run: async () => onChange(before) });
    } catch (err) {
      notify(failureText(err, "The text was not changed"), "error");
    } finally {
      setBusy(null);
    }
  };

  return (
    <div role="group" aria-label="Rewrite the message" className="flex flex-wrap items-center gap-1.5 text-[11px] text-[#5C6B5E]">
      <span>Make it</span>
      {STYLES.map(({ id, label }) => (
        <button
          key={id}
          type="button"
          disabled={busy !== null || !text.trim()}
          onClick={() => rewrite(id)}
          className="px-2 py-1 rounded-md border border-[#E5DDD0] bg-white hover:bg-[#F2ECE4] font-semibold text-[#2D3E35] cursor-pointer disabled:opacity-50"
        >
          {busy === id ? "Rewriting…" : label}
        </button>
      ))}
    </div>
  );
}

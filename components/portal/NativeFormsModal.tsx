"use client";

import React, { useState } from "react";
import { Check, Copy, ExternalLink, FileText, X } from "lucide-react";
import { notify } from "@/lib/portal-dialog";
import { RETREATS } from "@/lib/retreats";

interface NativeFormsModalProps {
  isOpen: boolean;
  onClose: () => void;
}

const LINKS = [
  ...RETREATS.filter((retreat) => retreat.status === "open").map((retreat) => ({
    title: `Booking form: ${retreat.title}`,
    description: `For someone who wants to book ${retreat.dates}. Their request arrives in the portal for you to approve.`,
    path: `/book?retreat=${retreat.id}`,
  })),
  {
    title: "Guest sign-in",
    description: "For guests with a booking: their retreat page, flight, passport and health details.",
    path: "/my-retreat/login",
  },
];

export default function NativeFormsModal({ isOpen, onClose }: NativeFormsModalProps) {
  const [copiedPath, setCopiedPath] = useState<string | null>(null);

  if (!isOpen) return null;

  const handleCopy = async (path: string) => {
    try {
      await navigator.clipboard.writeText(`${window.location.origin}${path}`);
      setCopiedPath(path);
      setTimeout(() => setCopiedPath(null), 2000);
    } catch {
      notify("The browser did not allow copying. Open the page and copy its address instead.", "error");
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4 sm:p-6 bg-[#1F2C25]/45 backdrop-blur-sm animate-in fade-in duration-200"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="guest-links-title"
        className="bg-[#FAF7F2] text-[#2D3E35] w-full max-w-2xl rounded-2xl border border-[#E5DDD0] shadow-2xl overflow-hidden flex flex-col max-h-[90vh]"
      >
        <div className="px-6 py-4 bg-white border-b border-[#E5DDD0] flex items-center justify-between">
          <div className="flex items-center space-x-2.5">
            <span className="p-2 rounded-lg bg-[#2D3E35] text-[#FAF7F2]">
              <FileText className="w-4 h-4" />
            </span>
            <div>
              <h3 id="guest-links-title" className="font-serif text-lg font-bold leading-tight">
                Links for guests
              </h3>
              <p className="text-xs text-[#5C6B5E]">Pages you can send to someone.</p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="p-1.5 text-[#5C6B5E] hover:text-[#2D3E35] rounded-md hover:bg-[#F2ECE4] cursor-pointer"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        <div className="p-6 overflow-y-auto space-y-3 text-xs">
          {LINKS.map(({ title, description, path }) => (
            <div key={path} className="p-4 rounded-xl bg-white border border-[#E5DDD0] space-y-2">
              <div className="font-bold text-sm">{title}</div>
              <p className="text-[#5C6B5E] leading-relaxed">{description}</p>
              <div className="flex flex-wrap items-center gap-2">
                <a
                  href={path}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center space-x-1 px-3 py-1.5 rounded-md bg-[#2D3E35] text-[#FAF7F2] font-semibold hover:bg-[#1F2C25] transition-colors"
                >
                  <span>Open</span>
                  <ExternalLink className="w-3 h-3" />
                </a>
                <button
                  type="button"
                  onClick={() => handleCopy(path)}
                  className="inline-flex items-center space-x-1 px-2.5 py-1.5 rounded-md border border-[#E5DDD0] bg-[#FAF7F2] hover:bg-[#F2ECE4] transition-colors cursor-pointer"
                >
                  {copiedPath === path ? <Check className="w-3 h-3 text-emerald-700" /> : <Copy className="w-3 h-3" />}
                  <span>{copiedPath === path ? "Copied" : "Copy link"}</span>
                </button>
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

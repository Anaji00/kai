"use client";

import React, { useState } from "react";
import { Sparkles } from "lucide-react";
import { whatsAppLink } from "@/lib/crm-display";
import { type AttendeeRow, missingForGuest } from "./rows";

export const MILESTONES = {
  "T-60": "60 days before the retreat (deposit and passport)",
  "T-30": "30 days before the retreat (balance and flights)",
  "T-14": "14 days before the retreat (waiver and diet)",
  "T-7": "7 days before the retreat (last arrival details)",
} as const;
export type Milestone = keyof typeof MILESTONES;

const CARDS_SHOWN = 6;

interface ChaserPanelProps {
  /** Every booked guest who still owes something. */
  rows: AttendeeRow[];
  averageReadiness: number;
  /** How many guests the button writes to. */
  recipientCount: number;
  onStage: (milestone: Milestone) => Promise<void>;
  onClose: () => void;
}

function checkInMessage(row: AttendeeRow, link: string): string {
  const missing = new Intl.ListFormat("en-US").format(missingForGuest(row));
  return (
    `Hi ${row.name.split(" ")[0]}, a quick check-in from KAI about ${row.sanctuaryName.split("(")[0].trim()}. ` +
    `We still need your ${missing}. You can send it here: ${link} Thank you!`
  );
}

export default function ChaserPanel({ rows, averageReadiness, recipientCount, onStage, onClose }: ChaserPanelProps) {
  const [milestone, setMilestone] = useState<Milestone>("T-30");
  const [staging, setStaging] = useState(false);
  const [showAll, setShowAll] = useState(false);

  const stage = async () => {
    setStaging(true);
    await onStage(milestone);
    setStaging(false);
  };

  return (
    <div className="rounded-xl border border-amber-300 bg-amber-50/70 p-3.5 space-y-3 animate-in fade-in text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-amber-200 pb-2.5">
        <div className="flex items-center gap-2">
          <Sparkles className="w-4 h-4 text-amber-700" />
          <span className="font-bold text-[#2D3E35]">What booked guests still owe us</span>
          <span className="rounded-full bg-white border border-amber-300 px-2 py-0.5 text-[10px] font-bold text-amber-900">
            Ready on average: {averageReadiness}%
          </span>
        </div>
        <div className="flex items-center gap-2 flex-wrap">
          <select
            value={milestone}
            aria-label="Which reminder"
            onChange={(e) => setMilestone(e.target.value as Milestone)}
            className="px-2 py-1 rounded-md border border-amber-300 bg-white text-[#2D3E35] text-[11px] font-semibold cursor-pointer"
          >
            {Object.entries(MILESTONES).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
          <button
            type="button"
            disabled={staging || recipientCount === 0}
            onClick={stage}
            className="px-2.5 py-1 rounded-md bg-[#2D3E35] hover:bg-[#1f2c25] disabled:opacity-50 text-white text-[11px] font-semibold cursor-pointer"
          >
            {staging ? "Writing..." : `Write ${recipientCount} reminder${recipientCount === 1 ? "" : "s"} for review`}
          </button>
          <button type="button" onClick={onClose} className="text-[#5C6B5E] hover:text-[#2D3E35] font-semibold cursor-pointer">
            Hide
          </button>
        </div>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-2.5">
        {(showAll ? rows : rows.slice(0, CARDS_SHOWN)).map((r) => {
          const checkInPath = `/my-retreat?ref=${encodeURIComponent(r.crmTripId || r.id)}`;
          const message = checkInMessage(r, `${window.location.origin}${checkInPath}`);
          const whatsApp = whatsAppLink(r.phone, message);
          const subject = encodeURIComponent("Your KAI retreat: a quick check-in");
          return (
            <div
              key={r.id}
              className="rounded-lg bg-white border border-[#E5DDD0] p-2.5 flex items-center justify-between gap-2"
            >
              <div className="min-w-0">
                <div className="font-bold text-[#2D3E35] truncate">{r.name}</div>
                <div className="text-[11px] text-amber-900">
                  Needs: <strong>{missingForGuest(r).join(", ")}</strong>
                </div>
              </div>
              <div className="flex items-center gap-1 shrink-0">
                <a
                  href={checkInPath}
                  className="px-2 py-1 rounded bg-[#2D3E35] hover:bg-[#1f2c25] text-[#FAF7F2] text-[10px] font-bold"
                  title="Open the guest's own check-in page"
                >
                  Check-in page
                </a>
                {whatsApp && (
                  <a
                    href={whatsApp}
                    target="_blank"
                    rel="noreferrer"
                    className="px-2 py-1 rounded bg-emerald-50 hover:bg-emerald-100 text-emerald-900 border border-emerald-200 text-[10px] font-bold"
                  >
                    WhatsApp
                  </a>
                )}
                {r.email && (
                  <a
                    href={`mailto:${encodeURIComponent(r.email).replace("%40", "@")}?subject=${subject}&body=${encodeURIComponent(message)}`}
                    className="px-2 py-1 rounded bg-[#FAF7F2] hover:bg-[#F2ECE4] text-[#2D3E35] border border-[#E5DDD0] text-[10px] font-semibold"
                  >
                    Email
                  </a>
                )}
              </div>
            </div>
          );
        })}
      </div>
      {rows.length > CARDS_SHOWN && (
        <button
          type="button"
          onClick={() => setShowAll((shown) => !shown)}
          className="text-[11px] font-semibold text-[#2D3E35] underline cursor-pointer"
        >
          {showAll ? "Show fewer" : `Show all ${rows.length}`}
        </button>
      )}
    </div>
  );
}

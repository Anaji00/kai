"use client";

import React, { useState } from "react";
import { DuplicateClientPair, mergeDuplicateClients } from "@/lib/sidecar-api";
import { askToConfirm } from "@/lib/portal-dialog";
import { realEmail, usd } from "@/lib/crm-display";

interface DuplicateReviewPanelProps {
  pairs: DuplicateClientPair[];
  onClose: () => void;
  onInspectGuest: (clientId: string) => void;
  /** Resolves once the list of duplicates is up to date again. */
  onMerged: (message: string) => Promise<void>;
  onNotify: (message: string) => void;
}

const LEVELS: Record<DuplicateClientPair["confidence_level"], { label: string; className: string }> = {
  HIGH: { label: "Very likely the same person", className: "bg-rose-50 text-rose-800 border-rose-200" },
  MEDIUM: { label: "Probably the same person", className: "bg-amber-50 text-amber-900 border-amber-200" },
  LOW: { label: "Could be two people", className: "bg-[#FAF7F2] text-[#5C6B5E] border-[#E5DDD0]" },
};

const pairKey = (pair: DuplicateClientPair) => `${pair.primary.id}_${pair.duplicate.id}`;

/** Side-by-side duplicates. Staff choose which record survives, because a merge can't be undone. */
export default function DuplicateReviewPanel({
  pairs,
  onClose,
  onInspectGuest,
  onMerged,
  onNotify,
}: DuplicateReviewPanelProps) {
  const [keepByPair, setKeepByPair] = useState<Record<string, string>>({});
  const [mergingKey, setMergingKey] = useState<string | null>(null);

  const handleMerge = async (pair: DuplicateClientPair) => {
    const key = pairKey(pair);
    const keepSecond = keepByPair[key] === pair.duplicate.id;
    const keep = keepSecond ? pair.duplicate : pair.primary;
    const remove = keepSecond ? pair.primary : pair.duplicate;
    const confirmed = await askToConfirm({
      title: `Merge ${remove.full_name} into ${keep.full_name}?`,
      body:
        `Keep: ${keep.full_name} (${keep.email})\nDelete: ${remove.full_name} (${remove.email})\n\n` +
        "Trips, tasks, notes and documents move to the record you keep. This cannot be undone.",
      confirmLabel: "Merge",
      danger: true,
    });
    if (!confirmed) return;
    setMergingKey(key);
    try {
      const res = await mergeDuplicateClients(keep.id, remove.id);
      // Until the list reloads, the deleted record is still on screen and could be merged again.
      await onMerged(`Merged ${res.merged_email} into ${keep.full_name}. Trips moved: ${res.moved_trips}. Tasks moved: ${res.moved_tasks}.`);
    } catch (err) {
      onNotify(`Notice: ${err instanceof Error ? err.message : "The records were not merged"}`);
    } finally {
      setMergingKey(null);
    }
  };

  return (
    <section
      aria-label="Possible duplicate guests"
      className="rounded-xl border border-[#E5DDD0] bg-white p-4 space-y-3 text-xs"
    >
      <div className="flex items-start justify-between gap-3">
        <div>
          <h2 className="font-serif font-bold text-sm text-[#2D3E35]">Possible duplicate guests ({pairs.length})</h2>
          <p className="text-[#5C6B5E] mt-0.5">Pick the record to keep, then merge. Families often share a phone, so check first.</p>
        </div>
        <button type="button" onClick={onClose} className="text-[#5C6B5E] hover:text-[#2D3E35] font-semibold cursor-pointer">
          Close
        </button>
      </div>

      {pairs.length === 0 && <p className="text-[#5C6B5E]">No duplicates found.</p>}

      {pairs.map((pair) => {
        const key = pairKey(pair);
        const keepId = keepByPair[key] || pair.primary.id;
        const level = LEVELS[pair.confidence_level];
        return (
          <div key={key} className="p-3 rounded-xl border border-[#E5DDD0] space-y-2.5">
            <div className="flex flex-wrap items-center gap-2">
              <span className={`px-2 py-0.5 rounded-full border font-semibold ${level.className}`}>{level.label}</span>
              <span className="text-[#5C6B5E]">{pair.reasons.join(", ")}</span>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              {[pair.primary, pair.duplicate].map((guest) => (
                <div
                  key={guest.id}
                  className={`p-2.5 rounded-lg border ${
                    keepId === guest.id ? "bg-emerald-50/60 border-emerald-300" : "bg-[#FAF7F2] border-[#E5DDD0]"
                  }`}
                >
                  <label className="flex items-start gap-2 cursor-pointer">
                    <input
                      type="radio"
                      name={`keep-${key}`}
                      checked={keepId === guest.id}
                      onChange={() => setKeepByPair((prev) => ({ ...prev, [key]: guest.id }))}
                      className="mt-0.5"
                    />
                    <span className="min-w-0">
                      <span className="block font-bold text-[#2D3E35]">
                        {guest.full_name}
                        <span className="font-normal text-[#5C6B5E]"> {keepId === guest.id ? "(keep)" : "(delete)"}</span>
                      </span>
                      <span className="block text-[#5C6B5E] break-words">
                        {realEmail(guest.email) || "No email"}, {guest.phone || "no phone"}
                      </span>
                      <span className="block text-[#5C6B5E]">
                        Trips: {guest.total_trips_count}. Spend: {usd(guest.total_lifetime_spend)}.
                      </span>
                    </span>
                  </label>
                  <button
                    type="button"
                    onClick={() => onInspectGuest(guest.id)}
                    className="mt-1.5 ml-5 font-semibold text-[#2D3E35] underline cursor-pointer"
                  >
                    Open profile
                  </button>
                </div>
              ))}
            </div>
            <button
              type="button"
              disabled={mergingKey !== null}
              onClick={() => handleMerge(pair)}
              className="px-3.5 py-2 rounded-lg bg-[#2D3E35] hover:bg-[#1f2c25] disabled:opacity-50 text-white font-bold cursor-pointer"
            >
              {mergingKey === key ? "Merging..." : "Merge these two"}
            </button>
          </div>
        );
      })}
    </section>
  );
}

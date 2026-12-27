"use client";

import React, { useState } from "react";
import { askToConfirm } from "@/lib/portal-dialog";
import { automateCrmTripOutreach, executeBulkTripAction } from "@/lib/sidecar-api";
import { exportGuestsCsv } from "./exports";
import { type AttendeeRow, STATUS_CONFIG } from "./rows";

interface BatchBarProps {
  /** The ticked guests, never empty. */
  selected: AttendeeRow[];
  runSave: (action: () => Promise<string>) => Promise<boolean>;
  onProblem: (message: string) => void;
  onClear: () => void;
}

const HOSTS = ["Kareena Islam", "Armaan Islam"];
const BUTTON =
  "px-2.5 py-1 bg-white/10 hover:bg-white/20 disabled:opacity-50 rounded-md font-semibold text-white transition-colors cursor-pointer";

const guests = (count: number) => `${count} ${count === 1 ? "guest" : "guests"}`;

type BulkResult = Awaited<ReturnType<typeof executeBulkTripAction>>;
const skippedText = (skipped: BulkResult["skipped"] = []) =>
  skipped.length > 0 ? ` Skipped: ${skipped.map((s) => `${s.client_name} (${s.reason})`).join("; ")}` : "";

export default function BatchBar({ selected, runSave, onProblem, onClear }: BatchBarProps) {
  const [host, setHost] = useState(HOSTS[0]);
  /** The note being written to the whole group, or null while its form is closed. */
  const [note, setNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const run = async (action: () => Promise<string>) => {
    setBusy(true);
    const saved = await runSave(action);
    setBusy(false);
    return saved;
  };

  const markAs = async (status: "Confirmed" | "Deposit Paid") => {
    // Only the ledger can say a deposit was paid.
    const eligible = selected.filter((r) => status === "Confirmed" || r.amountPaid > 0);
    if (eligible.length === 0) {
      onProblem("None of these guests has a payment on record. Record the payment first.");
      return;
    }
    const leftOut = selected.length - eligible.length;
    const unpaid = eligible.filter((r) => r.amountPaid <= 0).length;
    const confirmed = await askToConfirm({
      title: `Mark ${guests(eligible.length)} as ${status}?`,
      body: [
        unpaid > 0 && `${guests(unpaid)} of them without any payment on record.`,
        leftOut > 0 && `${guests(leftOut)} without a payment will be left as they are.`,
      ]
        .filter(Boolean)
        .join("\n"),
      confirmLabel: `Mark as ${status}`,
    });
    if (!confirmed) return;
    await run(async () => {
      const res = await executeBulkTripAction({
        trip_ids: eligible.map((r) => r.id),
        action: "update_status",
        value: STATUS_CONFIG[status].dbStatus,
      });
      return `Marked ${guests(res.affected_count)} as ${status}.${skippedText(res.skipped)}`;
    });
  };

  const recordWaivers = async () => {
    const unsigned = selected.filter((r) => r.waiverStatus === "Pending");
    if (unsigned.length === 0) {
      onProblem("Every selected guest already has a waiver on record.");
      return;
    }
    const confirmed = await askToConfirm({
      title: `Record ${unsigned.length === 1 ? "a signed waiver" : `${unsigned.length} signed waivers`}?`,
      body: `${unsigned.map((r) => r.name).join(", ")}\n\nOnly do this if you have each signed copy.`,
      confirmLabel: "I have the signed copies",
    });
    if (!confirmed) return;
    await run(async () => {
      const res = await executeBulkTripAction({ trip_ids: unsigned.map((r) => r.id), action: "sign_waivers" });
      const skipped = skippedText(res.skipped);
      if (res.affected_count === 0) throw new Error(`No waiver was recorded.${skipped}`);
      return `Recorded signed waivers for ${guests(res.affected_count)}.${skipped}`;
    });
  };

  const writeWelcomeEmails = () =>
    run(async () => {
      const failed: string[] = [];
      for (const r of selected) {
        await automateCrmTripOutreach(r.id, "draft_welcome").catch(() => failed.push(r.name));
      }
      window.dispatchEvent(new Event("drafts-updated"));
      const ready = `Welcome emails for ${guests(selected.length - failed.length)} are ready for review.`;
      if (failed.length > 0) throw new Error(`${ready} Not written: ${failed.join(", ")}`);
      return ready;
    });

  const assignHost = () =>
    run(async () => {
      const res = await executeBulkTripAction({ trip_ids: selected.map((r) => r.id), action: "assign_host", value: host });
      return `${host} now hosts ${guests(res.affected_count)}.`;
    });

  const writeGroupNote = async () => {
    const message = (note || "").trim();
    const saved = await run(async () => {
      const res = await executeBulkTripAction({ trip_ids: selected.map((r) => r.id), action: "stage_broadcast", message });
      window.dispatchEvent(new Event("drafts-updated"));
      return `The note to ${guests(res.staged_draft_ids.length)} is ready for review.`;
    });
    if (saved) setNote(null);
  };

  return (
    <div className="bg-[#2D3E35] text-[#FAF7F2] p-2.5 px-4 rounded-xl shadow-lg border border-[#3E5246] flex flex-wrap items-center justify-between gap-3 animate-in fade-in slide-in-from-top-1 text-xs">
      <span className="font-bold bg-[#FAF7F2]/20 px-2 py-0.5 rounded-full text-[11px]">{selected.length} selected</span>
      <div className="flex items-center gap-2 flex-wrap">
        <button type="button" disabled={busy} onClick={() => markAs("Confirmed")} className={BUTTON}>
          Mark as Confirmed
        </button>
        <button type="button" disabled={busy} onClick={() => markAs("Deposit Paid")} className={BUTTON}>
          Mark as Deposit Paid
        </button>
        <button type="button" disabled={busy} onClick={recordWaivers} className={BUTTON}>
          Waivers signed
        </button>
        <button type="button" disabled={busy} onClick={writeWelcomeEmails} className={BUTTON}>
          Write welcome emails
        </button>
        <button type="button" disabled={busy} onClick={() => setNote(note === null ? "" : null)} className={BUTTON}>
          Write to the group
        </button>
        <button type="button" onClick={() => exportGuestsCsv(selected, "Selected_Guests")} className={BUTTON}>
          Export CSV
        </button>
        <div className="inline-flex items-center gap-1 bg-white/10 rounded-md px-1.5 py-0.5">
          <select
            value={host}
            aria-label="Host"
            onChange={(e) => setHost(e.target.value)}
            className="bg-transparent text-white text-[11px] font-semibold focus:outline-none cursor-pointer"
          >
            {HOSTS.map((name) => (
              <option key={name} value={name} className="text-[#2D3E35]">
                Host: {name.split(" ")[0]}
              </option>
            ))}
          </select>
          <button
            type="button"
            disabled={busy}
            onClick={assignHost}
            className="px-2 py-0.5 bg-amber-500/80 hover:bg-amber-500 text-[#2D3E35] rounded text-[10px] font-bold cursor-pointer"
          >
            Assign
          </button>
        </div>
        <button type="button" onClick={onClear} className="px-2 py-1 text-stone-300 hover:text-white text-[11px] cursor-pointer">
          Clear selection
        </button>
      </div>
      {note !== null && (
        <div className="w-full pt-2 mt-1 border-t border-white/15 flex flex-wrap items-center gap-2">
          <input
            type="text"
            autoFocus
            value={note}
            onChange={(e) => setNote(e.target.value)}
            placeholder="Your message to the selected guests. You approve each one before it is sent."
            aria-label="Message to the selected guests"
            className="flex-1 min-w-[220px] px-3 py-1.5 rounded-md bg-white text-[#2D3E35] text-xs focus:outline-none"
          />
          <button
            type="button"
            disabled={busy || !note.trim()}
            onClick={writeGroupNote}
            className="px-3 py-1.5 bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-white rounded-md font-bold text-xs cursor-pointer"
          >
            Save for review
          </button>
        </div>
      )}
    </div>
  );
}

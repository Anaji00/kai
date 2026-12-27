"use client";

import React, { useState } from "react";
import { X } from "lucide-react";
import { recordCrmTripSplitPayment } from "@/lib/sidecar-api";
import { usd } from "@/lib/crm-display";
import type { AttendeeRow } from "./rows";

interface QuickPayDialogProps {
  row: AttendeeRow;
  onClose: () => void;
  runSave: (action: () => Promise<string>) => Promise<boolean>;
}

export default function QuickPayDialog({ row, onClose, runSave }: QuickPayDialogProps) {
  const [amount, setAmount] = useState(String(Math.max(0, row.balanceDue)));
  const [method, setMethod] = useState("Card / VAX Payment");
  const [reference, setReference] = useState("");
  const [saving, setSaving] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const received = Number(amount);
    if (!(received > 0)) return;
    setSaving(true);
    const saved = await runSave(async () => {
      // Without a reference the field stays empty. A made-up one would clash with the next payment that has none.
      await recordCrmTripSplitPayment(row.id, received, method, reference.trim(), "Recorded from the guest table", "USD", 1, received);
      window.dispatchEvent(new Event("drafts-updated"));
      return `Recorded ${usd(received)} from ${row.name}`;
    });
    setSaving(false);
    if (saved) onClose();
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-[#1F2C25]/45 backdrop-blur-xs"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <form
        onSubmit={handleSubmit}
        className="w-full max-w-sm bg-[#FAF7F2] border border-[#E5DDD0] rounded-2xl shadow-2xl p-5 space-y-3.5 text-xs text-[#2D3E35]"
      >
        <div className="flex items-center justify-between border-b border-[#E5DDD0] pb-2.5">
          <div>
            <h3 className="font-serif text-base font-bold text-[#2D3E35]">
              Record a payment from {row.name}
            </h3>
            <p className="text-[11px] text-[#5C6B5E]">
              Balance due: <strong className="text-[#C07D63]">${row.balanceDue.toLocaleString()}</strong> of ${row.totalPrice.toLocaleString()}
            </p>
          </div>
          <button
            type="button"
            onClick={() => onClose()}
            aria-label="Close"
              className="p-1 text-[#5C6B5E] hover:text-[#2D3E35] cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div>
          <label className="block text-[11px] font-semibold text-[#5C6B5E] mb-1">
            Amount (USD)
          </label>
          <input
            type="number"
            step="0.01"
            min="0.01"
            required
            value={amount}
            onChange={(e) => setAmount(e.target.value)}
            className="w-full px-3 py-2 rounded-lg bg-white border border-[#E5DDD0] text-sm font-mono font-semibold text-[#2D3E35] focus:outline-none focus:border-[#2D3E35]"
          />
        </div>

        <div>
          <label className="block text-[11px] font-semibold text-[#5C6B5E] mb-1">
            Method
          </label>
          <select
            value={method}
            onChange={(e) => setMethod(e.target.value)}
            className="w-full px-3 py-2 rounded-lg bg-white border border-[#E5DDD0] text-[#2D3E35]"
          >
            <option value="Card / VAX Payment">Card / VAX Payment</option>
            <option value="Bank Wire Transfer">Bank Wire Transfer</option>
            <option value="Zelle / Check">Zelle / Check</option>
          </select>
        </div>

        <div>
          <label className="block text-[11px] font-semibold text-[#5C6B5E] mb-1">
            Reference (optional)
          </label>
          <input
            type="text"
            value={reference}
            onChange={(e) => setReference(e.target.value)}
            placeholder="VAX or wire reference"
            className="w-full px-3 py-2 rounded-lg bg-white border border-[#E5DDD0] text-[#2D3E35]"
          />
        </div>

        <div className="flex items-center justify-end gap-2 pt-2 border-t border-[#E5DDD0]">
          <button
            type="button"
            onClick={() => onClose()}
            className="px-3 py-1.5 rounded-lg bg-[#F2ECE4] hover:bg-[#EBE3D8] text-[#2D3E35] font-medium cursor-pointer"
          >
            Cancel
          </button>
          <button
            type="submit"
            disabled={saving}
            className="px-4 py-1.5 rounded-lg bg-[#2D3E35] hover:bg-[#1F2C25] text-[#FAF7F2] font-semibold cursor-pointer disabled:opacity-50"
          >
            {saving ? "Saving…" : "Record payment"}
          </button>
        </div>
      </form>
    </div>
  );
}

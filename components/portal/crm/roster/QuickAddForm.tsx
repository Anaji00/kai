"use client";

import React, { useState } from "react";
import { Plus, UserPlus } from "lucide-react";
import { type CRMCohortItem, createCrmTrip } from "@/lib/sidecar-api";
import { ROOM_TIER_OPTIONS } from "./rows";

interface QuickAddFormProps {
  cohorts: CRMCohortItem[];
  onClose: () => void;
  onProblem: (message: string) => void;
  runSave: (action: () => Promise<string>) => Promise<boolean>;
}

/** Closes after saving, so the next guest starts from an empty form. */
export default function QuickAddForm({ cohorts, onClose, onProblem, runSave }: QuickAddFormProps) {
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [slug, setSlug] = useState("");
  const [room, setRoom] = useState("Oceanfront King Suite");
  const [total, setTotal] = useState("");
  const [paid, setPaid] = useState("");
  const [saving, setSaving] = useState(false);

  const cohort = cohorts.find((c) => c.slug === slug) || cohorts[0];
  const listPrice = cohort?.room_tiers.find((tier) => tier.name === room)?.price;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (saving || !cohort) return;
    const price = Number(total);
    const received = Number(paid || 0);
    if (!(price > 0) || !(received >= 0) || received > price) {
      onProblem("Enter the total price, and a paid amount no larger than it.");
      return;
    }
    setSaving(true);
    const saved = await runSave(async () => {
      // An existing guest is matched by email and keeps their profile as it is.
      await createCrmTrip({
        client_name: name.trim(),
        client_email: email.trim().toLowerCase(),
        sanctuary_slug: cohort.slug,
        title: cohort.title,
        dates: cohort.dates,
        room_tier: room,
        total_investment: price,
        ...(received > 0 ? { initial_amount_paid: received } : {}),
      });
      return `Added ${name.trim()} as ${received > 0 ? "a paid booking" : "a proposal, with nothing paid yet"}`;
    });
    setSaving(false);
    if (saved) onClose();
  };

  return (
    <form
      onSubmit={handleSubmit}
      className="bg-white rounded-xl border border-[#E5DDD0] p-4 shadow-xs space-y-3 animate-in fade-in"
    >
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2">
          <UserPlus className="w-4 h-4 text-[#2D3E35]" />
          <span className="text-xs font-bold uppercase tracking-wider text-[#2D3E35]">
            Add a guest and booking
          </span>
        </div>
        <button
          type="button"
          onClick={() => onClose()}
          className="text-[#5C6B5E] hover:text-[#2D3E35] text-xs font-semibold cursor-pointer"
        >
          Close
        </button>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-6 gap-2.5 items-end">
        <div>
          <label className="block text-[10px] font-semibold uppercase text-[#5C6B5E] mb-1">
            Guest Name *
          </label>
          <input
            type="text"
            required
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Full name"
            className="w-full px-3 py-1.5 text-xs rounded-lg border border-[#E5DDD0] bg-[#FAF7F2] focus:bg-white focus:outline-none focus:ring-1 focus:ring-[#2D3E35]"
          />
        </div>

        <div>
          <label className="block text-[10px] font-semibold uppercase text-[#5C6B5E] mb-1">
            Email *
          </label>
          <input
            type="email"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="Guest's own address"
            className="w-full px-3 py-1.5 text-xs rounded-lg border border-[#E5DDD0] bg-[#FAF7F2] focus:bg-white focus:outline-none focus:ring-1 focus:ring-[#2D3E35]"
          />
        </div>

        <div>
          <label className="block text-[10px] font-semibold uppercase text-[#5C6B5E] mb-1">
            Retreat
          </label>
          <select
            value={cohort?.slug || ""}
            onChange={(e) => setSlug(e.target.value)}
            className="w-full px-2.5 py-1.5 text-xs rounded-lg border border-[#E5DDD0] bg-[#FAF7F2] text-[#2D3E35] focus:bg-white focus:outline-none cursor-pointer"
          >
            {cohorts.map((c) => (
              <option key={c.slug} value={c.slug}>
                {c.title} ({c.dates})
              </option>
            ))}
          </select>
        </div>

        <div>
          <label className="block text-[10px] font-semibold uppercase text-[#5C6B5E] mb-1">
            Room
          </label>
          <select
            value={room}
            onChange={(e) => setRoom(e.target.value)}
            className="w-full px-2.5 py-1.5 text-xs rounded-lg border border-[#E5DDD0] bg-[#FAF7F2] text-[#2D3E35] focus:bg-white focus:outline-none cursor-pointer"
          >
            {ROOM_TIER_OPTIONS.map((r) => (
              <option key={r} value={r}>
                {r}
              </option>
            ))}
          </select>
        </div>

        <div className="grid grid-cols-2 gap-1.5">
          <div>
            <label className="block text-[10px] font-semibold uppercase text-[#5C6B5E] mb-1">
              Total ($) *
            </label>
            <input
              type="number"
              required
              min="1"
              step="0.01"
              value={total}
              onChange={(e) => setTotal(e.target.value)}
              placeholder={listPrice ? String(listPrice) : "Price"}
              className="w-full px-2 py-1.5 text-xs rounded-lg border border-[#E5DDD0] bg-[#FAF7F2] text-[#2D3E35] focus:bg-white focus:outline-none"
            />
          </div>
          <div>
            <label className="block text-[10px] font-semibold uppercase text-[#5C6B5E] mb-1">
              Paid ($)
            </label>
            <input
              type="number"
              min="0"
              step="0.01"
              placeholder="0"
              value={paid}
              onChange={(e) => setPaid(e.target.value)}
              className="w-full px-2 py-1.5 text-xs rounded-lg border border-[#E5DDD0] bg-[#FAF7F2] text-[#2D3E35] focus:bg-white focus:outline-none"
            />
          </div>
        </div>

        <button
          type="submit"
          disabled={saving || !name.trim() || !email.trim() || !cohort}
          className="inline-flex items-center justify-center gap-1.5 px-4 py-1.5 bg-[#2D3E35] hover:bg-[#1f2c25] disabled:opacity-50 text-white text-xs font-bold rounded-lg shadow-xs transition-colors cursor-pointer h-[32px]"
        >
          <Plus className="w-4 h-4 text-emerald-400" />
          <span>{saving ? "Adding…" : "Add Guest"}</span>
        </button>
      </div>
    </form>
  );
}

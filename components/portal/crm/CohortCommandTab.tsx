"use client";

import React, { useMemo, useState } from "react";
import { failureText } from "@/lib/api-error";
import { CRMClientItem, CRMCohortItem, CRMTripItem, createCrmCohort } from "@/lib/sidecar-api";
import { RETREATS } from "@/lib/retreats";
import { holdsPlace, sameSlug } from "@/lib/crm-display";
import CohortWorkspace, { type CohortCard } from "./CohortWorkspace";

interface CohortCommandTabProps {
  trips: CRMTripItem[];
  cohorts?: CRMCohortItem[];
  onRefresh: () => void;
  onCohortsChanged?: () => void;
  onNotify: (msg: string) => void;
  clients?: CRMClientItem[];
  onInspectGuest?: (clientId: string) => void;
  onInspectTrip?: (tripId: string) => void;
}

const FALLBACK_COHORTS: CohortCard[] = RETREATS.map((r) => ({
  slug: r.id === "riviera-2026" ? "riviera-maya" : r.id,
  title: r.title,
  dates: r.dates,
  capacity: r.spotsTotal || 14,
  taken: null,
  location: `${r.destination}, ${r.country}`,
  defaultDate: r.startDate || "",
}));

export default function CohortCommandTab({
  trips,
  cohorts = [],
  onRefresh,
  onCohortsChanged,
  onNotify,
  clients = [],
  onInspectGuest,
  onInspectTrip,
}: CohortCommandTabProps) {
  const cohortCards = useMemo<CohortCard[]>(() => {
    if (cohorts.length > 0) {
      return cohorts.map((c) => ({
        slug: c.slug,
        title: c.title,
        dates: c.dates,
        capacity: c.capacity_limit || 14,
        taken: c.places_taken,
        location: `${c.destination}, ${c.country}${c.gateway_airport ? ` (${c.gateway_airport})` : ""}`,
        // The first day this retreat's bookings start on.
        defaultDate: trips.find((t) => sameSlug(t.sanctuary_slug, c.slug) && t.starts_on)?.starts_on || "",
      }));
    }
    return FALLBACK_COHORTS;
  }, [cohorts, trips]);

  // The website's list stands in until the CRM's own has loaded, so the chosen retreat may not be in it any more.
  const [selectedSlug, setSelectedSlug] = useState("");
  const retreat = cohortCards.find((c) => sameSlug(c.slug, selectedSlug)) || cohortCards[0];
  const [creating, setCreating] = useState(false);

  const [showNewCohortModal, setShowNewCohortModal] = useState(false);
  const [newCohortTitle, setNewCohortTitle] = useState("");
  const [newCohortSlug, setNewCohortSlug] = useState("");
  const [newCohortDestination, setNewCohortDestination] = useState("");
  const [newCohortResort, setNewCohortResort] = useState("");
  const [newCohortAirport, setNewCohortAirport] = useState("PVR");
  const [newCohortDates, setNewCohortDates] = useState("");
  const [newCohortCap, setNewCohortCap] = useState(14);
  const [newCohortPrice, setNewCohortPrice] = useState("$2,650");
  const [newCohortSupplierCutoff, setNewCohortSupplierCutoff] = useState("");
  const [newCohortRoomingCutoff, setNewCohortRoomingCutoff] = useState("");

  const tripsIn = (slug: string) => trips.filter((t) => sameSlug(t.sanctuary_slug, slug));
  const unlinkedTrips = trips.filter(
    (t) => holdsPlace(t.status) && !cohortCards.some((c) => sameSlug(t.sanctuary_slug, c.slug))
  );

  const handleCreateCohortSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newCohortTitle.trim() || !newCohortDestination.trim() || !newCohortDates.trim()) return;
    setCreating(true);
    try {
      const slug =
        newCohortSlug.trim() ||
        `${newCohortDestination.toLowerCase().replace(/[^a-z0-9]+/g, "-")}-${new Date().getFullYear() + 1}`;
      const res = await createCrmCohort({
        slug,
        title: newCohortTitle.trim(),
        destination: newCohortDestination.trim(),
        country: "Mexico",
        resort_name: newCohortResort.trim() || newCohortDestination.trim(),
        gateway_airport: newCohortAirport.trim().toUpperCase() || "PVR",
        dates: newCohortDates.trim(),
        capacity_limit: Number(newCohortCap) || 14,
        investment_starting: newCohortPrice.trim() || "$2,650",
        supplier_deposit_cutoff: newCohortSupplierCutoff || undefined,
        rooming_list_cutoff: newCohortRoomingCutoff || undefined,
      });
      onNotify(`${res.cohort.title} was created.`);
      setSelectedSlug(res.cohort.slug);
      setShowNewCohortModal(false);
      setNewCohortTitle("");
      setNewCohortSlug("");
      setNewCohortDestination("");
      setNewCohortResort("");
      setNewCohortDates("");
      onCohortsChanged?.();
      onRefresh();
    } catch (err) {
      onNotify(`Notice: ${failureText(err, "The retreat was not created")}`);
    } finally {
      setCreating(false);
    }
  };

  return (
    <div className="space-y-6">
      {/* 1. Cohort Selector Cards + Dynamic "+ New Retreat Cohort" Button */}
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-semibold text-[#5C6B5E]">
          Retreats ({cohortCards.length})
        </span>
        <button
          type="button"
          onClick={() => setShowNewCohortModal((prev) => !prev)}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#2D3E35] hover:bg-[#1f2c25] text-[#FAF7F2] text-xs font-bold transition-colors cursor-pointer"
        >
          <span>{showNewCohortModal ? "Close" : "+ New retreat"}</span>
        </button>
      </div>

      {showNewCohortModal && (
        <form
          onSubmit={handleCreateCohortSubmit}
          className="bg-white p-5 rounded-xl border border-[#2D3E35]/30 shadow-sm space-y-3 text-xs animate-in fade-in"
        >
          <div className="font-serif font-bold text-sm text-[#2D3E35]">
            New retreat
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
            <input
              type="text"
              required
              value={newCohortTitle}
              onChange={(e) => setNewCohortTitle(e.target.value)}
              placeholder="Retreat Title (e.g. Cabo Autumn Reset)"
              className="px-3 py-2 rounded-lg border border-[#E5DDD0] bg-[#FAF7F2]"
            />
            <input
              type="text"
              required
              value={newCohortDestination}
              onChange={(e) => setNewCohortDestination(e.target.value)}
              placeholder="Destination (e.g. Los Cabos, BCS)"
              className="px-3 py-2 rounded-lg border border-[#E5DDD0] bg-[#FAF7F2]"
            />
            <input
              type="text"
              required
              value={newCohortDates}
              onChange={(e) => setNewCohortDates(e.target.value)}
              placeholder="Dates (e.g. Nov 11–14, 2027)"
              className="px-3 py-2 rounded-lg border border-[#E5DDD0] bg-[#FAF7F2]"
            />
            <input
              type="text"
              value={newCohortResort}
              onChange={(e) => setNewCohortResort(e.target.value)}
              placeholder="Host Resort Name"
              className="px-3 py-2 rounded-lg border border-[#E5DDD0] bg-[#FAF7F2]"
            />
            <input
              type="text"
              value={newCohortSlug}
              onChange={(e) => setNewCohortSlug(e.target.value)}
              placeholder="Web address name (filled in if blank)"
              title="The last part of the page address, such as cozumel-2027"
              className="px-3 py-2 rounded-lg border border-[#E5DDD0] bg-[#FAF7F2] font-mono"
            />
            <input
              type="text"
              value={newCohortAirport}
              onChange={(e) => setNewCohortAirport(e.target.value)}
              placeholder="Airport Code (e.g. SJD)"
              className="px-3 py-2 rounded-lg border border-[#E5DDD0] bg-[#FAF7F2] font-mono uppercase"
            />
            <div className="grid grid-cols-2 gap-2">
              <input
                type="number"
                min={1}
                max={60}
                value={newCohortCap}
                onChange={(e) => setNewCohortCap(Number(e.target.value))}
                placeholder="Cap (14)"
                className="px-3 py-2 rounded-lg border border-[#E5DDD0] bg-[#FAF7F2]"
              />
              <input
                type="text"
                value={newCohortPrice}
                onChange={(e) => setNewCohortPrice(e.target.value)}
                placeholder="$2,650"
                className="px-3 py-2 rounded-lg border border-[#E5DDD0] bg-[#FAF7F2]"
              />
            </div>
            <div className="grid grid-cols-2 gap-2">
              <input
                type="date"
                value={newCohortSupplierCutoff}
                onChange={(e) => setNewCohortSupplierCutoff(e.target.value)}
                title="Resort deposit deadline"
                aria-label="Resort deposit deadline"
                className="px-2 py-2 rounded-lg border border-[#E5DDD0] bg-[#FAF7F2]"
              />
              <input
                type="date"
                value={newCohortRoomingCutoff}
                onChange={(e) => setNewCohortRoomingCutoff(e.target.value)}
                title="Rooming list deadline"
                aria-label="Rooming list deadline"
                className="px-2 py-2 rounded-lg border border-[#E5DDD0] bg-[#FAF7F2]"
              />
            </div>
          </div>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => setShowNewCohortModal(false)}
              className="px-3 py-1.5 rounded-lg border border-[#E5DDD0] text-[#5C6B5E] font-semibold cursor-pointer"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={creating}
              className="px-4 py-1.5 rounded-lg bg-[#2D3E35] hover:bg-[#1f2c25] text-white font-bold cursor-pointer disabled:opacity-50"
            >
              {creating ? "Creating..." : "Create retreat"}
            </button>
          </div>
        </form>
      )}

      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-3.5">
        {cohortCards.map((cohort) => {
          const count = cohort.taken ?? tripsIn(cohort.slug).filter((t) => holdsPlace(t.status)).length;
          const pct = Math.min(100, Math.round((count / cohort.capacity) * 100));
          const isSelected = retreat?.slug === cohort.slug;

          return (
            <button
              key={cohort.slug}
              onClick={() => setSelectedSlug(cohort.slug)}
              aria-pressed={isSelected}
              className={`text-left p-4 rounded-xl border transition-all cursor-pointer ${
                isSelected
                  ? "bg-[#2D3E35] text-[#FAF7F2] border-[#2D3E35] shadow-md ring-2 ring-[#C07D63]/30"
                  : "bg-white text-[#2D3E35] border-[#E5DDD0] hover:border-[#2D3E35]/40"
              }`}
            >
              <div className="flex items-center justify-between text-[10px] font-mono uppercase tracking-wider opacity-80">
                <span className="font-semibold">{cohort.location}</span>
                <span className="px-1.5 py-0.5 rounded bg-black/10 font-bold">
                  {count} / {cohort.capacity} places
                </span>
              </div>
              <div className="font-serif font-bold text-sm mt-1.5 line-clamp-1">{cohort.title}</div>
              <div className="text-[11px] opacity-80 mt-0.5">{cohort.dates}</div>
              <div className="mt-3 w-full h-1.5 rounded-full bg-black/15 overflow-hidden">
                <div
                  className={`h-full rounded-full transition-all duration-300 ${
                    isSelected ? "bg-[#C07D63]" : "bg-[#2D3E35]"
                  }`}
                  style={{ width: `${pct}%` }}
                />
              </div>
            </button>
          );
        })}
      </div>

      {unlinkedTrips.length > 0 && (
        <div className="p-3 rounded-xl bg-amber-50 border border-amber-200 text-xs text-amber-950">
          <strong>Not counted in any retreat ({unlinkedTrips.length}):</strong>{" "}
          {unlinkedTrips.map((t, i) => (
            <React.Fragment key={t.id}>
              {i > 0 && ", "}
              <button type="button" onClick={() => onInspectTrip?.(t.id)} className="underline font-semibold cursor-pointer">
                {t.client_name}
              </button>
            </React.Fragment>
          ))}
          . Open each booking and choose its retreat.
        </div>
      )}

      {retreat && (
        <CohortWorkspace
          // A new retreat starts with nothing chosen, typed or loaded for the one before.
          key={retreat.slug}
          retreat={retreat}
          canChangeCapacity={cohorts.length > 0}
          trips={trips}
          clients={clients}
          onRefresh={onRefresh}
          onCohortsChanged={onCohortsChanged}
          onNotify={onNotify}
          onInspectGuest={onInspectGuest}
          onInspectTrip={onInspectTrip}
        />
      )}
    </div>
  );
}

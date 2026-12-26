"use client";

import React, { useState, useEffect } from "react";
import {
  Utensils,
  BedDouble,
  CheckCircle2,
  Users,
  Calendar,
  Printer,
  Clock,
  UserCheck,
} from "lucide-react";
import { printCohortManifest } from "@/lib/print-export";
import {
  CRMTripItem,
  CRMClientItem,
  CRMCohortItem,
  RoommateSoloGuest,
  fetchSanctuaryDietaryManifest,
  scheduleBodyworkSession,
  executeCopilotCrmAction,
  createCrmCohort,
  updateCrmCohort,
  promoteWaitlistGuest,
  fetchRoommateMatches,
  pairCohortRoommates,
} from "@/lib/sidecar-api";
import { RETREATS } from "@/lib/retreats";
import { DIET_UNKNOWN, careNotes, flightLabel, holdsPlace, isWaitlistedTrip, realEmail, sameSlug, tripStatusLabel, usd } from "@/lib/crm-display";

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

const FALLBACK_COHORTS = RETREATS.map((r) => ({
  slug: r.id === "riviera-2026" ? "riviera-maya" : r.id,
  title: r.title,
  dates: r.dates,
  capacity: r.spotsTotal || 14,
  taken: null as number | null,
  location: `${r.destination}, ${r.country}`,
  defaultDate: r.startDate || "",
  resort_name: r.locationDetails || r.destination,
  deposit_due_date: null as string | null,
  final_payment_due_date: null as string | null,
  supplier_deposit_cutoff: null as string | null,
  rooming_list_cutoff: null as string | null,
  attrition_cutoff: null as string | null,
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
  const cohortCards = React.useMemo(() => {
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
        resort_name: c.resort_name || c.destination,
        deposit_due_date: c.deposit_due_date || null,
        final_payment_due_date: c.final_payment_due_date || null,
        supplier_deposit_cutoff: c.supplier_deposit_cutoff || null,
        rooming_list_cutoff: c.rooming_list_cutoff || null,
        attrition_cutoff: c.attrition_cutoff || null,
      }));
    }
    return FALLBACK_COHORTS;
  }, [cohorts, trips]);

  const [selectedSlug, setSelectedSlug] = useState<string>(cohortCards[0]?.slug || "");
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [rosterViewMode, setRosterViewMode] = useState<"guests" | "suite_board">("guests");
  const [pairingPrimaryTripId, setPairingPrimaryTripId] = useState<string>("");
  const [pairingCompanionName, setPairingCompanionName] = useState<string>("");
  const [pairingCompanionEmail, setPairingCompanionEmail] = useState<string>("");

  // New Retreat Cohort Modal State
  const [showNewCohortModal, setShowNewCohortModal] = useState(false);
  const [newCohortTitle, setNewCohortTitle] = useState("");
  const [newCohortSlug, setNewCohortSlug] = useState("");
  const [newCohortDestination, setNewCohortDestination] = useState("");
  const [newCohortCountry, setNewCohortCountry] = useState("Mexico");
  const [newCohortResort, setNewCohortResort] = useState("");
  const [newCohortAirport, setNewCohortAirport] = useState("PVR");
  const [newCohortDates, setNewCohortDates] = useState("");
  const [newCohortCap, setNewCohortCap] = useState(14);
  const [newCohortPrice, setNewCohortPrice] = useState("$2,650");
  const [newCohortSupplierCutoff, setNewCohortSupplierCutoff] = useState("");
  const [newCohortRoomingCutoff, setNewCohortRoomingCutoff] = useState("");

  // The new size typed for the open retreat, or null while the form is closed
  const [capacityInput, setCapacityInput] = useState<string | null>(null);

  // Solo Roommate Matcher State
  const [soloGuests, setSoloGuests] = useState<RoommateSoloGuest[]>([]);
  const [suggestedPairs, setSuggestedPairs] = useState<
    Array<{ guest_a: RoommateSoloGuest; guest_b: RoommateSoloGuest; reason: string }>
  >([]);
  const [rmGuestA, setRmGuestA] = useState("");
  const [rmGuestB, setRmGuestB] = useState("");
  const [rmSplitEvenly, setRmSplitEvenly] = useState(true);
  const [showRoommatePanel, setShowRoommatePanel] = useState(false);

  // Result states for live visual inspection
  const [dietaryManifest, setDietaryManifest] = useState<{
    sanctuary_slug: string;
    total_guests: number;
    category_summary: Record<string, number>;
    kitchen_manifest: Array<{
      guest_name: string;
      room_tier: string;
      dietary_notes: string;
      allergy_source_notes?: string | null;
      clinical_flags: string[];
      chef_kitchen_protocol: string[];
    }>;
  } | null>(null);

  const [bodyworkFeedback, setBodyworkFeedback] = useState<{
    success: boolean;
    message: string;
  } | null>(null);

  const tripsIn = (slug: string) => trips.filter((t) => sameSlug(t.sanctuary_slug, slug));
  const cohortTrips = tripsIn(selectedSlug).filter((t) => holdsPlace(t.status));
  const waitlistTrips = tripsIn(selectedSlug).filter((t) => isWaitlistedTrip(t.status));
  const unlinkedTrips = trips.filter(
    (t) => holdsPlace(t.status) && !cohortCards.some((c) => sameSlug(t.sanctuary_slug, c.slug))
  );
  /** Diet, plus any allergy written in the health notes. Other health notes stay out of resort lists. */
  const dietFor = (trip: CRMTripItem): string => careNotes(trip.dietary_notes, trip.allergy_notes) || DIET_UNKNOWN;
  const currentCohortMeta =
    cohortCards.find((c) => c.slug === selectedSlug) || cohortCards[0] || FALLBACK_COHORTS[0];

  // Website bookings without a trip hold a place too, so this can be more than the guests listed below.
  const placesTaken = currentCohortMeta.taken ?? cohortTrips.length;
  const placesOpen = Math.max(0, currentCohortMeta.capacity - placesTaken);
  const newCapacity = Number(capacityInput);
  const capacityIsValid = Number.isInteger(newCapacity) && newCapacity >= 1 && newCapacity <= 200;

  useEffect(() => {
    fetchRoommateMatches(selectedSlug)
      .then((res) => {
        setSoloGuests(res.solo_guests || []);
        setSuggestedPairs(res.suggested_pairs || []);
      })
      .catch(() => {
        setSoloGuests([]);
        setSuggestedPairs([]);
      });
  }, [selectedSlug, trips.length]);

  const handleCreateCohortSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newCohortTitle.trim() || !newCohortDestination.trim() || !newCohortDates.trim()) return;
    setBusyAction("create_cohort");
    try {
      const slug =
        newCohortSlug.trim() ||
        `${newCohortDestination.toLowerCase().replace(/[^a-z0-9]+/g, "-")}-${new Date().getFullYear() + 1}`;
      const res = await createCrmCohort({
        slug,
        title: newCohortTitle.trim(),
        destination: newCohortDestination.trim(),
        country: newCohortCountry.trim() || "Mexico",
        resort_name: newCohortResort.trim() || newCohortDestination.trim(),
        gateway_airport: newCohortAirport.trim().toUpperCase() || "PVR",
        dates: newCohortDates.trim(),
        capacity_limit: Number(newCohortCap) || 14,
        investment_starting: newCohortPrice.trim() || "$2,650",
        supplier_deposit_cutoff: newCohortSupplierCutoff || undefined,
        rooming_list_cutoff: newCohortRoomingCutoff || undefined,
      });
      onNotify(`Created new retreat cohort "${res.cohort.title}" (${res.cohort.slug}).`);
      setSelectedSlug(res.cohort.slug);
      setCapacityInput(null);
      setShowNewCohortModal(false);
      setNewCohortTitle("");
      setNewCohortSlug("");
      setNewCohortDestination("");
      setNewCohortResort("");
      setNewCohortDates("");
      onCohortsChanged?.();
      onRefresh();
    } catch (err) {
      onNotify(`Notice: ${err instanceof Error ? err.message : "Could not create cohort"}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleSaveCapacity = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!capacityIsValid) return;
    setBusyAction("save_capacity");
    try {
      const { cohort } = await updateCrmCohort(selectedSlug, { capacity_limit: newCapacity });
      onNotify(`${cohort.title} now takes ${cohort.capacity_limit} guests (${cohort.spots_remaining} open).`);
      setCapacityInput(null);
      onCohortsChanged?.();
    } catch (err) {
      onNotify(`Notice: ${err instanceof Error ? err.message : "The capacity was not changed"}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handlePromoteWaitlist = async (tripId?: string) => {
    setBusyAction("promote_waitlist");
    try {
      const res = await promoteWaitlistGuest(selectedSlug, { trip_id: tripId, hold_hours: 48 });
      notifyDraftUpdate(
        `Promoted ${res.guest_name} from Waitlist (${res.spots_remaining} spots left). 48h Hold Invite staged (Draft #${res.draft_id}).`
      );
      onCohortsChanged?.();
      onRefresh();
    } catch (err) {
      onNotify(`Notice: ${err instanceof Error ? err.message : "Could not promote waitlisted guest"}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handlePairRoommates = async (tripA: string, tripB: string) => {
    if (!tripA || !tripB || tripA === tripB) {
      onNotify("Select two different solo guests to pair as roommates.");
      return;
    }
    setBusyAction("pair_roommates");
    try {
      const res = await pairCohortRoommates(selectedSlug, {
        primary_trip_id: tripA,
        secondary_trip_id: tripB,
        shared_room_tier: "Shared Double-Occupancy Oceanfront Suite",
        split_folio_evenly: rmSplitEvenly,
      });
      notifyDraftUpdate(
        `Paired ${res.paired.join(" & ")} in ${res.room_tier}${res.split_folio_evenly ? " (Folio split 50/50)" : ""} . ${res.draft_ids.length === 2 ? "An introduction email for each guest is" : "The introduction email is"} waiting for approval.`
      );
      setRmGuestA("");
      setRmGuestB("");
      onRefresh();
    } catch (err) {
      onNotify(`Notice: ${err instanceof Error ? err.message : "Could not pair roommates"}`);
    } finally {
      setBusyAction(null);
    }
  };

  // Bodywork scheduler inputs (Idiot-proofed: auto-binds to first guest or selected guest)
  const [selectedGuestId, setSelectedGuestId] = useState<string>("");
  const [bodyworkGuestName, setBodyworkGuestName] = useState("");
  const [bodyworkGuestEmail, setBodyworkGuestEmail] = useState("");
  const [bodyworkPractitioner, setBodyworkPractitioner] = useState("Mateo Silva (Massage & Bodywork)");
  const [bodyworkTimeSlot, setBodyworkTimeSlot] = useState("14:00");
  const [bodyworkDate, setBodyworkDate] = useState(currentCohortMeta.defaultDate);

  // Synchronize bodywork guest defaults when cohort changes
  useEffect(() => {
    setBodyworkDate(currentCohortMeta.defaultDate);
    if (cohortTrips.length > 0) {
      setSelectedGuestId(cohortTrips[0].id);
      setBodyworkGuestName(cohortTrips[0].client_name);
      setBodyworkGuestEmail(cohortTrips[0].client_email);
    } else {
      setSelectedGuestId("custom");
      setBodyworkGuestName("");
      setBodyworkGuestEmail("");
    }
  }, [selectedSlug, trips.length]);

  const handleGuestSelectChange = (id: string) => {
    setSelectedGuestId(id);
    if (id === "custom") {
      setBodyworkGuestName("");
      setBodyworkGuestEmail("");
    } else {
      const match = cohortTrips.find((t) => t.id === id);
      if (match) {
        setBodyworkGuestName(match.client_name);
        setBodyworkGuestEmail(match.client_email);
      }
    }
  };

  const handleQuickBookGuest = (trip: CRMTripItem) => {
    setSelectedGuestId(trip.id);
    setBodyworkGuestName(trip.client_name);
    setBodyworkGuestEmail(trip.client_email);
    // Smooth scroll down to scheduler
    const el = document.getElementById("bodywork-scheduler-section");
    if (el) {
      el.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  };

  const notifyDraftUpdate = (msg: string) => {
    onNotify(msg);
    if (typeof window !== "undefined") {
      window.dispatchEvent(new Event("drafts-updated"));
    }
  };

  const handlePairAndSplit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trip = cohortTrips.find((t) => t.id === pairingPrimaryTripId);
    const companion = pairingCompanionName.trim();
    const companionEmail = pairingCompanionEmail.trim();
    if (!trip) {
      onNotify("Notice: Choose the guest who is sharing their room.");
      return;
    }
    if (
      companion.toLowerCase() === trip.client_name.trim().toLowerCase() ||
      companionEmail.toLowerCase() === trip.client_email.trim().toLowerCase()
    ) {
      onNotify("Notice: The roommate must be a different person from the guest.");
      return;
    }
    const confirmed = window.confirm(
      `Split ${trip.client_name}'s ${usd(trip.total_investment)} booking in half with ${companion} (${companionEmail})?\n\n` +
        `Each of them will owe ${usd(trip.total_investment / 2)}. No payment is recorded.`
    );
    if (!confirmed) return;
    setBusyAction("pair_split");
    try {
      const res = await executeCopilotCrmAction({
        form_type: "split_companion_folio",
        action_type: "split_companion_folio",
        target_id: trip.id,
        sanctuary_slug: selectedSlug,
        fields: {
          primary_name: trip.client_name,
          companion_name: companion,
          companion_email: companionEmail,
          total_investment: trip.total_investment,
          room_tier: trip.room_tier,
        },
      });
      if (!res.success) throw new Error(res.summary || "The booking was not split");
      setPairingPrimaryTripId("");
      setPairingCompanionName("");
      setPairingCompanionEmail("");
      notifyDraftUpdate(res.summary || `Split ${trip.client_name}'s booking with ${companion}.`);
      onRefresh();
    } catch (err) {
      onNotify(`Notice: ${err instanceof Error ? err.message : "The booking was not split"}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleLoadDietaryManifest = async () => {
    setBusyAction("manifest");
    try {
      const res = await fetchSanctuaryDietaryManifest(selectedSlug);
      setDietaryManifest(res);
      onNotify(
        `Loaded diets and allergies for ${res.total_guests} guests.`
      );
    } catch (err: unknown) {
      onNotify(`Notice: ${err instanceof Error ? err.message : "Failed to load dietary manifest"}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleScheduleBodywork = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!bodyworkGuestName.trim() || !bodyworkGuestEmail.trim()) {
      onNotify("Please select or enter a guest name and email.");
      return;
    }
    setBusyAction("bodywork");
    setBodyworkFeedback(null);
    try {
      const res = await scheduleBodyworkSession(selectedSlug, {
        practitioner_name: bodyworkPractitioner,
        practitioner_service: "60-Min Private Massage & Bodywork",
        client_name: bodyworkGuestName,
        client_email: bodyworkGuestEmail,
        session_date: bodyworkDate,
        requested_time_slot: bodyworkTimeSlot,
        duration_minutes: 60,
      });
      if (res.allocated) {
        setBodyworkFeedback({
          success: true,
          message: `Booked: ${bodyworkGuestName} confirmed with ${res.practitioner} at ${res.time} on ${res.date}.`,
        });
        notifyDraftUpdate(
          `Locked 1:1 Bodywork Slot: ${bodyworkGuestName} with ${res.practitioner} at ${res.time} on ${res.date} (Draft #${res.draft_id}).`
        );
      } else {
        setBodyworkFeedback({
          success: false,
          message: `Slot Conflict: ${bodyworkTimeSlot} is reserved. Auto-offered adjacent opening at ${res.offered_adjacent_slot} for ${bodyworkGuestName}.`,
        });
        notifyDraftUpdate(
          `Slot Conflict Resolved: ${bodyworkTimeSlot} already booked. Automatically reserved ${res.offered_adjacent_slot} for ${bodyworkGuestName} (Draft #${res.draft_id}).`
        );
      }
    } catch (err: unknown) {
      onNotify(`Notice: ${err instanceof Error ? err.message : "Failed bodywork scheduling"}`);
    } finally {
      setBusyAction(null);
    }
  };

  return (
    <div className="space-y-6">
      {/* 1. Cohort Selector Cards + Dynamic "+ New Retreat Cohort" Button */}
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-semibold text-[#5C6B5E]">
          Active Retreat Cohorts ({cohortCards.length}) — synced live with database
        </span>
        <button
          type="button"
          onClick={() => setShowNewCohortModal((prev) => !prev)}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#2D3E35] hover:bg-[#1f2c25] text-[#FAF7F2] text-xs font-bold transition-colors cursor-pointer"
        >
          <span>{showNewCohortModal ? "Close Cohort Form" : "+ New Retreat Cohort"}</span>
        </button>
      </div>

      {showNewCohortModal && (
        <form
          onSubmit={handleCreateCohortSubmit}
          className="bg-white p-5 rounded-xl border border-[#2D3E35]/30 shadow-sm space-y-3 text-xs animate-in fade-in"
        >
          <div className="font-serif font-bold text-sm text-[#2D3E35]">
            Launch New Retreat Cohort (2027 / 2028+)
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
              placeholder="URL Slug (auto if blank)"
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
                title="Supplier Deposit Cutoff"
                className="px-2 py-2 rounded-lg border border-[#E5DDD0] bg-[#FAF7F2]"
              />
              <input
                type="date"
                value={newCohortRoomingCutoff}
                onChange={(e) => setNewCohortRoomingCutoff(e.target.value)}
                title="Rooming List Cutoff"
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
              disabled={busyAction === "create_cohort"}
              className="px-4 py-1.5 rounded-lg bg-[#2D3E35] hover:bg-[#1f2c25] text-white font-bold cursor-pointer disabled:opacity-50"
            >
              {busyAction === "create_cohort" ? "Creating..." : "Create Retreat Cohort"}
            </button>
          </div>
        </form>
      )}

      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-3.5">
        {cohortCards.map((cohort) => {
          const count = cohort.taken ?? tripsIn(cohort.slug).filter((t) => holdsPlace(t.status)).length;
          const pct = Math.min(100, Math.round((count / cohort.capacity) * 100));
          const isSelected = selectedSlug === cohort.slug;

          return (
            <button
              key={cohort.slug}
              onClick={() => {
                setSelectedSlug(cohort.slug);
                setCapacityInput(null);
              }}
              className={`text-left p-4 rounded-xl border transition-all cursor-pointer ${
                isSelected
                  ? "bg-[#2D3E35] text-[#FAF7F2] border-[#2D3E35] shadow-md ring-2 ring-[#C07D63]/30"
                  : "bg-white text-[#2D3E35] border-[#E5DDD0] hover:border-[#2D3E35]/40"
              }`}
            >
              <div className="flex items-center justify-between text-[10px] font-mono uppercase tracking-wider opacity-80">
                <span className="font-semibold">{cohort.slug}</span>
                <span className="px-1.5 py-0.5 rounded bg-black/10 font-bold">
                  {count} / {cohort.capacity} Places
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

      {/* 2. Master Cohort Command & Manifest Header */}
      <div className="bg-white p-5 rounded-xl border border-[#E5DDD0] shadow-xs space-y-5">
        <div className="flex flex-col md:flex-row md:items-center justify-between gap-3 border-b border-[#E5DDD0] pb-4">
          <div>
            <div className="flex items-center space-x-2">
              <span className="px-2 py-0.5 text-[10px] font-mono uppercase font-bold bg-[#C07D63]/15 text-[#C07D63] border border-[#C07D63]/30 rounded">
                Sanctuary Retreat Cohort
              </span>
              <h2 className="font-serif text-xl font-bold text-[#2D3E35]">
                {currentCohortMeta.title}
              </h2>
            </div>
            <p className="text-xs text-[#5C6B5E] mt-1">
              {currentCohortMeta.location} &middot; {currentCohortMeta.dates} &middot;{" "}
              <strong>{cohortTrips.length}</strong> Registered Guests &middot; {placesTaken} of{" "}
              {currentCohortMeta.capacity} places taken
              {placesTaken > cohortTrips.length &&
                ` (${placesTaken - cohortTrips.length} by website bookings without a trip)`}
              {cohorts.length > 0 && capacityInput === null && (
                <button
                  type="button"
                  onClick={() => setCapacityInput(String(currentCohortMeta.capacity))}
                  className="ml-2 underline font-semibold text-[#2D3E35] cursor-pointer"
                >
                  Change capacity
                </button>
              )}
            </p>
            {capacityInput !== null && (
              <form onSubmit={handleSaveCapacity} className="mt-2 space-y-1.5 text-xs">
                <div className="flex flex-wrap items-center gap-2">
                  <label htmlFor="cohort-capacity" className="font-semibold text-[#2D3E35]">
                    Guests this retreat can take
                  </label>
                  <input
                    id="cohort-capacity"
                    type="number"
                    min={1}
                    max={200}
                    required
                    autoFocus
                    value={capacityInput}
                    onChange={(e) => setCapacityInput(e.target.value)}
                    className="w-20 px-2 py-1.5 rounded-lg border border-[#E5DDD0] bg-[#FAF7F2]"
                  />
                  <button
                    type="submit"
                    disabled={!capacityIsValid || newCapacity === currentCohortMeta.capacity || busyAction !== null}
                    className="px-3 py-1.5 rounded-lg bg-[#2D3E35] hover:bg-[#1f2c25] text-white font-bold cursor-pointer disabled:opacity-50"
                  >
                    {busyAction === "save_capacity" ? "Saving..." : "Save"}
                  </button>
                  <button
                    type="button"
                    onClick={() => setCapacityInput(null)}
                    className="px-3 py-1.5 rounded-lg border border-[#E5DDD0] text-[#5C6B5E] font-semibold cursor-pointer"
                  >
                    Cancel
                  </button>
                </div>
                {capacityIsValid && newCapacity < placesTaken && (
                  <p className="text-amber-800">
                    {placesTaken} places are already taken. Nobody loses theirs, but no one can be added until fewer than{" "}
                    {newCapacity} are taken.
                  </p>
                )}
                <p className="text-[#5C6B5E]">The website shows the new number within a minute or two.</p>
              </form>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {soloGuests.length > 0 && (
              <button
                type="button"
                onClick={() => setShowRoommatePanel((prev) => !prev)}
                className={`inline-flex items-center space-x-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold border transition-colors cursor-pointer ${
                  showRoommatePanel
                    ? "bg-[#2D3E35] text-white border-[#2D3E35]"
                    : "bg-[#FAF7F2] hover:bg-[#F2ECE4] text-[#2D3E35] border-[#E5DDD0]"
                }`}
              >
                <BedDouble className="w-3.5 h-3.5 text-emerald-700" />
                <span>Roommates ({soloGuests.length})</span>
              </button>
            )}
            <button
              onClick={() => {
                printCohortManifest({
                  title: currentCohortMeta.title,
                  dates: currentCohortMeta.dates,
                  location: currentCohortMeta.location,
                  capacity: currentCohortMeta.capacity,
                  guests: cohortTrips.map((t) => ({
                    guest_name: t.client_name,
                    room_tier: t.room_tier || "Not assigned",
                    dietary_notes: dietFor(t),
                    clinical_flags: t.clinical_flags || [],
                    flight: flightLabel(t) || undefined,
                    arrival: t.smart_flight?.arrival_time || undefined,
                  })),
                  kitchen_protocols: dietaryManifest?.kitchen_manifest?.map(
                    (k) => `${k.guest_name}: ${k.chef_kitchen_protocol.join("; ")}`
                  ),
                });
              }}
              className="inline-flex items-center space-x-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-[#FAF7F2] hover:bg-[#F2ECE4] text-[#2D3E35] border border-[#E5DDD0] transition-colors cursor-pointer"
              title="Print rooming and guest manifest"
            >
              <Printer className="w-3.5 h-3.5 text-[#2D3E35]" />
              <span>Rooming List</span>
            </button>
            <button
              onClick={handleLoadDietaryManifest}
              disabled={busyAction !== null}
              className="inline-flex items-center space-x-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-[#FAF7F2] hover:bg-[#F2ECE4] text-[#2D3E35] border border-[#E5DDD0] transition-colors cursor-pointer"
            >
              <Utensils className="w-3.5 h-3.5 text-[#C07D63]" />
              <span>Diets and allergies</span>
            </button>
          </div>
        </div>

        {/* Waitlist & Roommate Panels (Render ONLY when active/toggled to avoid empty bloat) */}
        {(waitlistTrips.length > 0 || showRoommatePanel) && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 pt-1">
          {waitlistTrips.length > 0 && (
          <div className="rounded-xl border border-[#E5DDD0] bg-[#FAF7F2] p-4 space-y-2.5 text-xs">
            <div className="flex items-center justify-between gap-2">
              <div className="font-serif font-bold text-[#2D3E35] flex items-center gap-1.5">
                <Clock className="w-4 h-4 text-[#C07D63]" />
                <span>Waitlist Queue ({waitlistTrips.length})</span>
              </div>
              <span className="text-[10px] font-mono px-2 py-0.5 rounded-full bg-white border border-[#E5DDD0] text-[#5C6B5E]">
                {placesOpen} Spot(s) Open
              </span>
            </div>
            <div className="space-y-2">
              {waitlistTrips.map((wt) => (
                <div
                  key={wt.id}
                  className="flex items-center justify-between gap-2 p-2.5 rounded-lg bg-white border border-[#E5DDD0]"
                >
                  <div>
                    <div className="font-bold text-[#2D3E35]">{wt.client_name}</div>
                    <div className="text-[10px] text-[#5C6B5E]">
                      {wt.room_tier} · {wt.client_email}
                    </div>
                  </div>
                  <button
                    type="button"
                    disabled={busyAction !== null || placesOpen === 0}
                    onClick={() => handlePromoteWaitlist(wt.id)}
                    className="px-2.5 py-1 rounded-md bg-emerald-700 hover:bg-emerald-800 disabled:opacity-40 text-white text-[11px] font-bold cursor-pointer shrink-0"
                  >
                    Promote (48h Hold)
                  </button>
                </div>
              ))}
            </div>
          </div>
          )}

          {showRoommatePanel && (
          <div className="rounded-xl border border-[#E5DDD0] bg-[#FAF7F2] p-4 space-y-2.5 text-xs">
            <div className="flex items-center justify-between gap-2">
              <div className="font-serif font-bold text-[#2D3E35] flex items-center gap-1.5">
                <BedDouble className="w-4 h-4 text-emerald-700" />
                <span>Solo Roommate Matcher ({soloGuests.length})</span>
              </div>
              <label className="inline-flex items-center gap-1 text-[10px] text-[#5C6B5E] cursor-pointer">
                <input
                  type="checkbox"
                  checked={rmSplitEvenly}
                  onChange={(e) => setRmSplitEvenly(e.target.checked)}
                  className="rounded border-[#E5DDD0]"
                />
                Split 50/50
              </label>
            </div>
            {suggestedPairs.length > 0 && (
              <div className="space-y-1.5">
                {suggestedPairs.map((pair, idx) => (
                  <div
                    key={idx}
                    className="flex items-center justify-between gap-2 p-2 rounded-lg bg-emerald-50 border border-emerald-200"
                  >
                    <div className="text-[11px] text-emerald-950">
                      <strong>{pair.guest_a.client_name}</strong> + <strong>{pair.guest_b.client_name}</strong>
                    </div>
                    <button
                      type="button"
                      disabled={busyAction !== null}
                      onClick={() => handlePairRoommates(pair.guest_a.trip_id, pair.guest_b.trip_id)}
                      className="px-2.5 py-1 rounded-md bg-emerald-800 hover:bg-emerald-900 text-white text-[10px] font-bold cursor-pointer shrink-0"
                    >
                      Pair
                    </button>
                  </div>
                ))}
              </div>
            )}
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
              <select
                value={rmGuestA}
                onChange={(e) => setRmGuestA(e.target.value)}
                className="px-2.5 py-1.5 rounded-lg border border-[#E5DDD0] bg-white text-[11px]"
              >
                <option value="">Guest A…</option>
                {soloGuests.map((g) => (
                  <option key={g.trip_id} value={g.trip_id}>
                    {g.seeking_roommate ? "★ " : ""}{g.client_name}
                  </option>
                ))}
              </select>
              <select
                value={rmGuestB}
                onChange={(e) => setRmGuestB(e.target.value)}
                className="px-2.5 py-1.5 rounded-lg border border-[#E5DDD0] bg-white text-[11px]"
              >
                <option value="">Guest B…</option>
                {soloGuests.filter((g) => g.trip_id !== rmGuestA).map((g) => (
                  <option key={g.trip_id} value={g.trip_id}>
                    {g.seeking_roommate ? "★ " : ""}{g.client_name}
                  </option>
                ))}
              </select>
              <button
                type="button"
                disabled={busyAction !== null || !rmGuestA || !rmGuestB}
                onClick={() => handlePairRoommates(rmGuestA, rmGuestB)}
                className="px-3 py-1.5 rounded-lg bg-[#2D3E35] hover:bg-[#1f2c25] disabled:opacity-40 text-white text-[11px] font-bold cursor-pointer"
              >
                Pair
              </button>
            </div>
          </div>
          )}
        </div>
        )}

        {/* 3. Confirmed Cohort Guest Roster & Visual Suite Pairing Board */}
        <div>
          <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
            <h3 className="font-serif text-sm font-bold text-[#2D3E35] flex items-center space-x-2">
              <Users className="w-4 h-4 text-[#C07D63]" />
              <span>Cohort Guest &amp; Villa Roster ({cohortTrips.length} Guests)</span>
            </h3>
            <div className="flex items-center gap-2">
              <div className="bg-[#FAF7F2] p-0.5 rounded-lg border border-[#E5DDD0] flex items-center text-[11px]">
                <button
                  type="button"
                  onClick={() => setRosterViewMode("guests")}
                  className={`px-2.5 py-1 rounded-md font-semibold cursor-pointer transition-colors ${
                    rosterViewMode === "guests"
                      ? "bg-[#2D3E35] text-[#FAF7F2]"
                      : "text-[#5C6B5E] hover:text-[#2D3E35]"
                  }`}
                >
                  Guest Cards
                </button>
                <button
                  type="button"
                  onClick={() => setRosterViewMode("suite_board")}
                  className={`px-2.5 py-1 rounded-md font-semibold cursor-pointer transition-colors ${
                    rosterViewMode === "suite_board"
                      ? "bg-[#2D3E35] text-[#FAF7F2]"
                      : "text-[#5C6B5E] hover:text-[#2D3E35]"
                  }`}
                >
                  Visual Suite &amp; Roommate Board
                </button>
              </div>
            </div>
          </div>

          {rosterViewMode === "suite_board" && (
            <div className="mb-4 p-4 rounded-xl bg-[#FAF7F2] border border-[#E5DDD0] space-y-3 animate-in fade-in text-xs">
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 border-b border-[#E5DDD0] pb-2.5">
                <div>
                  <span className="text-[10px] font-mono uppercase font-bold text-[#C07D63] block">
                    Visual Suite Allocation &amp; 50/50 Roommate Pairing
                  </span>
                  <div className="font-serif font-bold text-sm text-[#2D3E35]">
                    Pair Solo Travelers or Split Any Shared Suite 50/50
                  </div>
                </div>
                <form
                  onSubmit={handlePairAndSplit}
                  className="flex flex-wrap items-center gap-2"
                >
                  <select
                    value={pairingPrimaryTripId}
                    aria-label="Guest sharing their room"
                    required
                    onChange={(e) => setPairingPrimaryTripId(e.target.value)}
                    className="px-2.5 py-1.5 rounded-lg border border-[#E5DDD0] bg-white text-xs font-semibold text-[#2D3E35]"
                  >
                    <option value="">Choose a guest</option>
                    {cohortTrips.map((t) => (
                      <option key={t.id} value={t.id}>
                        {t.client_name} ({t.room_tier || "no room"})
                      </option>
                    ))}
                  </select>
                  <input
                    type="text"
                    value={pairingCompanionName}
                    onChange={(e) => setPairingCompanionName(e.target.value)}
                    placeholder="Roommate's full name"
                    aria-label="Roommate's full name"
                    required
                    className="px-2.5 py-1.5 rounded-lg border border-[#E5DDD0] bg-white text-xs text-[#2D3E35]"
                  />
                  <input
                    type="email"
                    value={pairingCompanionEmail}
                    onChange={(e) => setPairingCompanionEmail(e.target.value)}
                    placeholder="Roommate's email"
                    aria-label="Roommate's email"
                    required
                    className="px-2.5 py-1.5 rounded-lg border border-[#E5DDD0] bg-white text-xs text-[#2D3E35]"
                  />
                  <button
                    type="submit"
                    disabled={busyAction === "pair_split" || cohortTrips.length === 0}
                    className="px-3 py-1.5 rounded-lg bg-emerald-800 hover:bg-emerald-900 text-white text-xs font-bold cursor-pointer disabled:opacity-50"
                  >
                    {busyAction === "pair_split" ? "Splitting..." : "Pair & Split 50/50"}
                  </button>
                </form>
              </div>

              {/* Grouped by Room / Villa Tier */}
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                {Array.from(
                  cohortTrips.reduce((acc, t) => {
                    const tier = t.room_tier || "Room not assigned";
                    acc.set(tier, [...(acc.get(tier) || []), t]);
                    return acc;
                  }, new Map<string, CRMTripItem[]>())
                ).map(([tier, tierTrips]) => (
                  <div
                    key={tier}
                    className="p-3 rounded-xl bg-white border border-[#E5DDD0] space-y-2"
                  >
                    <div className="flex items-center justify-between">
                      <span className="font-serif font-bold text-xs text-[#2D3E35] flex items-center gap-1.5">
                        <BedDouble className="w-3.5 h-3.5 text-[#C07D63]" />
                        <span>{tier}</span>
                      </span>
                      <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-[#FAF7F2] border border-[#E5DDD0] text-[#5C6B5E]">
                        {tierTrips.length} Assigned
                      </span>
                    </div>
                    <div className="space-y-1.5">
                      {tierTrips.map((t) => (
                        <div
                          key={t.id}
                          className="flex items-center justify-between p-2 rounded-lg bg-[#FAF7F2] border border-[#E5DDD0] text-[11px]"
                        >
                          <div>
                            <span className="font-bold text-[#2D3E35]">{t.client_name}</span>
                            <span className="text-[#5C6B5E] ml-1.5">
                              (${t.total_investment.toLocaleString()} USD)
                            </span>
                          </div>
                          <span className="font-mono text-[10px] text-emerald-800 font-semibold">
                            {/50%\s*Split/i.test(t.title || "") ? "Split 50/50" : "One bill"}
                          </span>
                        </div>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {cohortTrips.length === 0 ? (
            <div className="p-6 rounded-xl bg-[#FAF7F2] border border-[#E5DDD0] text-center space-y-1">
              <Users className="w-6 h-6 text-[#5C6B5E]/50 mx-auto" />
              <div className="font-serif font-bold text-sm text-[#2D3E35]">
                No guests registered in this cohort yet
              </div>
              <p className="text-xs text-[#5C6B5E]">
                Use New Booking at the top of the page to add a guest to {currentCohortMeta.title}.
              </p>
            </div>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
              {cohortTrips.map((trip) => (
                <div
                  key={trip.id}
                  className="p-3.5 rounded-xl bg-[#FAF7F2] border border-[#E5DDD0] flex flex-col justify-between space-y-2 hover:border-[#2D3E35]/30 transition-all"
                >
                  <div>
                    <div className="flex items-start justify-between gap-1">
                      <div>
                        {onInspectGuest ? (
                          <button
                            type="button"
                            onClick={() => {
                              if (trip.client_id) {
                                onInspectGuest(trip.client_id);
                              } else {
                                const matched = clients.find(
                                  (c) => c.email.toLowerCase() === trip.client_email.toLowerCase()
                                );
                                if (matched) onInspectGuest(matched.id);
                              }
                            }}
                            className="font-serif font-bold text-sm text-[#2D3E35] hover:text-emerald-800 text-left transition-colors cursor-pointer"
                            title="Inspect Guest Dossier & Clearance"
                          >
                            {trip.client_name}
                          </button>
                        ) : (
                          <div className="font-serif font-bold text-sm text-[#2D3E35]">
                            {trip.client_name}
                          </div>
                        )}
                        <div className="text-[11px] text-[#5C6B5E]">{realEmail(trip.client_email) || "No email"}</div>
                      </div>
                      <span className="px-2 py-0.5 rounded text-[10px] font-mono font-bold bg-white border border-[#E5DDD0] text-[#2D3E35]">
                        {tripStatusLabel(trip.status)}
                      </span>
                    </div>

                    {onInspectTrip ? (
                      <button
                        type="button"
                        onClick={() => onInspectTrip(trip.id)}
                        className="mt-2 text-xs font-semibold text-[#2D3E35] hover:text-emerald-800 flex items-center space-x-1.5 text-left transition-colors cursor-pointer"
                        title="Click to view or edit reservation itinerary"
                      >
                        <BedDouble className="w-3.5 h-3.5 text-[#C07D63] shrink-0" />
                        <span className="line-clamp-1">{trip.room_tier || "Room not assigned"}</span>
                      </button>
                    ) : (
                      <div className="mt-2 text-xs font-semibold text-[#2D3E35] flex items-center space-x-1.5">
                        <BedDouble className="w-3.5 h-3.5 text-[#C07D63] shrink-0" />
                        <span className="line-clamp-1">{trip.room_tier || "Room not assigned"}</span>
                      </div>
                    )}

                    <div className="mt-1 text-[11px] text-[#5C6B5E] flex items-start space-x-1">
                      <Utensils className="w-3 h-3 mt-0.5 text-amber-700 shrink-0" />
                      <span className="line-clamp-3">{dietFor(trip)}</span>
                    </div>
                  </div>

                  <div className="pt-2 border-t border-[#E5DDD0]/70 flex items-center justify-between">
                    <span className="text-[10px] font-mono text-[#5C6B5E]">
                      ${(trip.paid_amount || 0).toLocaleString()} / ${trip.total_investment.toLocaleString()}
                    </span>
                    <button
                      type="button"
                      onClick={() => handleQuickBookGuest(trip)}
                      className="px-2 py-0.5 rounded text-[11px] font-semibold bg-white hover:bg-[#2D3E35] text-[#2D3E35] hover:text-[#FAF7F2] border border-[#E5DDD0] transition-colors cursor-pointer flex items-center space-x-1"
                      title="Schedule 1:1 Bodywork"
                    >
                      <Calendar className="w-3 h-3 text-[#C07D63]" />
                      <span>Book 1:1</span>
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Live Output Drawers (Dietary Matrix / Fleet Clustering / Allergen Audit) */}
        {dietaryManifest && (
          <div className="p-4 rounded-xl bg-[#FAF7F2] border border-[#E5DDD0] space-y-3 animate-in fade-in">
            <div className="flex items-center justify-between">
              <div className="font-serif font-bold text-sm text-[#2D3E35]">
                Diets and allergies ({dietaryManifest.total_guests} guests)
              </div>
              <button
                onClick={() => setDietaryManifest(null)}
                className="text-xs text-[#5C6B5E] hover:text-[#2D3E35] font-semibold cursor-pointer"
              >
                Close
              </button>
            </div>
            <div className="flex flex-wrap gap-2">
              {Object.entries(dietaryManifest.category_summary || {}).map(([cat, count]) => (
                <span
                  key={cat}
                  className="px-2.5 py-1 rounded-md bg-white border border-[#E5DDD0] text-xs font-mono font-semibold text-[#2D3E35]"
                >
                  {cat.replace(/_/g, " ").toLowerCase()}: {count}
                </span>
              ))}
            </div>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5 max-h-60 overflow-y-auto">
              {dietaryManifest.kitchen_manifest.map((item, idx) => (
                <div key={idx} className="p-3 rounded-lg bg-white border border-[#E5DDD0] text-xs space-y-1">
                  <div className="flex items-center justify-between font-bold text-[#2D3E35]">
                    <span>{item.guest_name}</span>
                    <span className="text-[10px] font-mono text-[#5C6B5E]">{item.room_tier}</span>
                  </div>
                  <div className="text-[#5C6B5E] text-[11px]">{item.dietary_notes}</div>
                  {item.allergy_source_notes && (
                    <div className="text-rose-800 text-[11px]">Health notes: {item.allergy_source_notes}</div>
                  )}
                  <div className="flex flex-wrap gap-1 pt-1">
                    {item.chef_kitchen_protocol.map((p, i) => (
                      <span
                        key={i}
                        className="px-1.5 py-0.5 rounded bg-amber-50 border border-amber-200 text-amber-900 text-[10px] font-mono"
                      >
                        {p}
                      </span>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}

      </div>

      {/* 5. 1:1 Spa & Wellness Session Scheduling */}
      <div id="bodywork-scheduler-section" className="bg-white p-5 rounded-xl border border-[#E5DDD0] shadow-xs space-y-3">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 border-b border-[#E5DDD0] pb-3">
          <div>
            <h3 className="font-serif text-base font-bold text-[#2D3E35] flex items-center space-x-2">
              <Calendar className="w-4 h-4 text-[#C07D63]" />
              <span>1:1 Spa &amp; Wellness Session Scheduling</span>
            </h3>
            <p className="text-xs text-[#5C6B5E] mt-0.5">
              Prevents double-booking of 1:1 spa and wellness sessions and suggests the next open time slot if taken.
            </p>
          </div>
        </div>

        {bodyworkFeedback && (
          <div
            className={`p-3 rounded-lg text-xs flex items-center justify-between ${
              bodyworkFeedback.success
                ? "bg-emerald-50 text-emerald-950 border border-emerald-200"
                : "bg-amber-50 text-amber-950 border border-amber-200"
            }`}
          >
            <div className="flex items-center space-x-2">
              {bodyworkFeedback.success ? (
                <CheckCircle2 className="w-4 h-4 text-emerald-600 shrink-0" />
              ) : (
                <Clock className="w-4 h-4 text-amber-600 shrink-0" />
              )}
              <span>{bodyworkFeedback.message}</span>
            </div>
            <button
              onClick={() => setBodyworkFeedback(null)}
              className="text-[10px] font-bold underline cursor-pointer ml-2"
            >
              Dismiss
            </button>
          </div>
        )}

        <form onSubmit={handleScheduleBodywork} className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3 items-end">
          {/* Guest Selector Dropdown */}
          <div>
            <label className="block text-[10px] font-semibold uppercase text-[#5C6B5E] mb-1">
              Select Guest
            </label>
            <select
              value={selectedGuestId}
              onChange={(e) => handleGuestSelectChange(e.target.value)}
              className="w-full px-2.5 py-1.5 text-xs rounded-lg border border-[#E5DDD0] bg-[#FAF7F2] font-semibold text-[#2D3E35]"
            >
              {cohortTrips.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.client_name}
                </option>
              ))}
              <option value="custom">+ Manual / Other Guest</option>
            </select>
          </div>

          {/* Guest Email or Manual Name */}
          <div>
            <label className="block text-[10px] font-semibold uppercase text-[#5C6B5E] mb-1">
              {selectedGuestId === "custom" ? "Guest Name & Email" : "Guest Email"}
            </label>
            {selectedGuestId === "custom" ? (
              <div className="grid grid-cols-2 gap-1.5">
                <input
                  type="text"
                  placeholder="Name"
                  value={bodyworkGuestName}
                  onChange={(e) => setBodyworkGuestName(e.target.value)}
                  className="w-full px-2 py-1.5 text-xs rounded-lg border border-[#E5DDD0] bg-[#FAF7F2]"
                  required
                />
                <input
                  type="email"
                  placeholder="Email"
                  value={bodyworkGuestEmail}
                  onChange={(e) => setBodyworkGuestEmail(e.target.value)}
                  className="w-full px-2 py-1.5 text-xs rounded-lg border border-[#E5DDD0] bg-[#FAF7F2]"
                  required
                />
              </div>
            ) : (
              <input
                type="email"
                value={bodyworkGuestEmail}
                readOnly
                className="w-full px-2.5 py-1.5 text-xs rounded-lg border border-[#E5DDD0] bg-[#FAF7F2] text-[#5C6B5E]"
              />
            )}
          </div>

          {/* Practitioner */}
          <div>
            <label className="block text-[10px] font-semibold uppercase text-[#5C6B5E] mb-1">
              Practitioner &amp; Modality
            </label>
            <select
              value={bodyworkPractitioner}
              onChange={(e) => setBodyworkPractitioner(e.target.value)}
              className="w-full px-2.5 py-1.5 text-xs rounded-lg border border-[#E5DDD0] bg-[#FAF7F2] text-[#2D3E35]"
            >
              <option value="Mateo Silva (Massage & Bodywork)">Mateo Silva (Massage &amp; Bodywork)</option>
              <option value="Sofia Mendez (Acupuncture)">Sofia Mendez (Acupuncture)</option>
              <option value="Kareena Islam, RN (Wellness Check-In)">Kareena Islam, RN (Wellness Check-In)</option>
            </select>
          </div>

          {/* Date & Slot */}
          <div className="grid grid-cols-2 gap-2">
            <div>
              <label className="block text-[10px] font-semibold uppercase text-[#5C6B5E] mb-1">Date</label>
              <input
                type="date"
                value={bodyworkDate}
                required
                onChange={(e) => setBodyworkDate(e.target.value)}
                className="w-full px-2 py-1.5 text-xs rounded-lg border border-[#E5DDD0] bg-[#FAF7F2] text-[#2D3E35]"
              />
            </div>
            <div>
              <label className="block text-[10px] font-semibold uppercase text-[#5C6B5E] mb-1">Time Slot</label>
              <select
                value={bodyworkTimeSlot}
                onChange={(e) => setBodyworkTimeSlot(e.target.value)}
                className="w-full px-2 py-1.5 text-xs rounded-lg border border-[#E5DDD0] bg-[#FAF7F2] font-semibold text-[#2D3E35]"
              >
                <option value="10:00">10:00 AM</option>
                <option value="14:00">2:00 PM</option>
                <option value="15:30">3:30 PM</option>
                <option value="17:00">5:00 PM</option>
              </select>
            </div>
          </div>

          <button
            type="submit"
            disabled={busyAction !== null}
            className="w-full py-2 px-3 rounded-lg bg-[#2D3E35] hover:bg-[#1f2c25] text-[#FAF7F2] text-xs font-semibold transition-colors cursor-pointer disabled:opacity-50 flex items-center justify-center space-x-1.5"
          >
            <UserCheck className="w-3.5 h-3.5 text-[#C07D63]" />
            <span>{busyAction === "bodywork" ? "Locking Slot..." : "Lock 1:1 Session"}</span>
          </button>
        </form>
      </div>
    </div>
  );
}

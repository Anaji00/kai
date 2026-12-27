"use client";

import React, { useEffect, useRef, useState } from "react";
import { BedDouble, Calendar, Clock, Printer, Users, Utensils } from "lucide-react";
import AskBox from "@/components/portal/AskBox";
import { failureText } from "@/lib/api-error";
import { askToConfirm } from "@/lib/portal-dialog";
import { printCohortManifest } from "@/lib/print-export";
import {
  CRMClientItem,
  CRMTripItem,
  fetchRoommateMatches,
  fetchSanctuaryDietaryManifest,
  pairCohortRoommates,
  promoteWaitlistGuest,
  splitCrmTrip,
  updateCrmCohort,
} from "@/lib/sidecar-api";
import { DIET_UNKNOWN, careNotes, flightLabel, holdsPlace, isWaitlistedTrip, realEmail, sameSlug, tripStatusLabel, usd } from "@/lib/crm-display";
import SessionScheduler from "./SessionScheduler";

/** A retreat as the Cohorts tab shows it. */
export interface CohortCard {
  slug: string;
  title: string;
  dates: string;
  capacity: number;
  /** Places taken according to the server, or null when only the website's list is known. */
  taken: number | null;
  location: string;
  defaultDate: string;
}

interface CohortWorkspaceProps {
  retreat: CohortCard;
  canChangeCapacity: boolean;
  trips: CRMTripItem[];
  clients: CRMClientItem[];
  onRefresh: () => void;
  onCohortsChanged?: () => void;
  onNotify: (msg: string) => void;
  onInspectGuest?: (clientId: string) => void;
  onInspectTrip?: (tripId: string) => void;
}

type DietaryManifest = Awaited<ReturnType<typeof fetchSanctuaryDietaryManifest>>;
type RoommateMatches = Pick<Awaited<ReturnType<typeof fetchRoommateMatches>>, "solo_guests" | "suggested_pairs">;

const NO_MATCHES: RoommateMatches = { solo_guests: [], suggested_pairs: [] };

/** Diet, plus any allergy written in the health notes. Other health notes stay out of resort lists. */
const dietFor = (trip: CRMTripItem): string => careNotes(trip.dietary_notes, trip.allergy_notes) || DIET_UNKNOWN;

/** Everything about one retreat. The parent gives it the retreat as key, so nothing carries over to the next one. */
export default function CohortWorkspace({
  retreat,
  canChangeCapacity,
  trips,
  clients,
  onRefresh,
  onCohortsChanged,
  onNotify,
  onInspectGuest,
  onInspectTrip,
}: CohortWorkspaceProps) {
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [rosterViewMode, setRosterViewMode] = useState<"guests" | "suite_board">("guests");
  const [pairingPrimaryTripId, setPairingPrimaryTripId] = useState("");
  const [pairingCompanionName, setPairingCompanionName] = useState("");
  const [pairingCompanionEmail, setPairingCompanionEmail] = useState("");
  // The new size typed for this retreat, or null while the form is closed
  const [capacityInput, setCapacityInput] = useState<string | null>(null);
  const [matches, setMatches] = useState<RoommateMatches>(NO_MATCHES);
  const [rmGuestA, setRmGuestA] = useState("");
  const [rmGuestB, setRmGuestB] = useState("");
  const [rmSplitEvenly, setRmSplitEvenly] = useState(true);
  const [showRoommatePanel, setShowRoommatePanel] = useState(false);
  const [dietaryManifest, setDietaryManifest] = useState<DietaryManifest | null>(null);
  /** The guest chosen for a 1:1 session, or "" for the first one on the list. */
  const [sessionGuestId, setSessionGuestId] = useState("");
  const isOpen = useRef(true);

  const retreatTrips = trips.filter((t) => sameSlug(t.sanctuary_slug, retreat.slug));
  const cohortTrips = retreatTrips.filter((t) => holdsPlace(t.status));
  const waitlistTrips = retreatTrips.filter((t) => isWaitlistedTrip(t.status));
  const { solo_guests: soloGuests, suggested_pairs: suggestedPairs } = matches;

  // Website bookings without a trip hold a place too, so this can be more than the guests listed below.
  const placesTaken = retreat.taken ?? cohortTrips.length;
  const placesOpen = Math.max(0, retreat.capacity - placesTaken);
  const newCapacity = Number(capacityInput);
  const capacityIsValid = Number.isInteger(newCapacity) && newCapacity >= 1 && newCapacity <= 200;

  useEffect(() => {
    isOpen.current = true;
    return () => {
      isOpen.current = false;
    };
  }, []);

  useEffect(() => {
    let current = true;
    fetchRoommateMatches(retreat.slug)
      .then((found) => current && setMatches(found))
      .catch(() => current && setMatches(NO_MATCHES));
    return () => {
      current = false;
    };
  }, [retreat.slug, trips]);

  const handleSaveCapacity = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!capacityIsValid) return;
    setBusyAction("save_capacity");
    try {
      const { cohort } = await updateCrmCohort(retreat.slug, { capacity_limit: newCapacity });
      onNotify(`${cohort.title} now takes ${cohort.capacity_limit} guests (${cohort.spots_remaining} open).`);
      setCapacityInput(null);
      onCohortsChanged?.();
    } catch (err) {
      onNotify(`Notice: ${failureText(err, "The capacity was not changed")}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handlePromoteWaitlist = async (tripId?: string) => {
    setBusyAction("promote_waitlist");
    try {
      const res = await promoteWaitlistGuest(retreat.slug, { trip_id: tripId, hold_hours: 48 });
      notifyDraftUpdate(
        `${res.guest_name} has a place for 48 hours (${res.spots_remaining} left after this). The invitation email is waiting for approval.`
      );
      onCohortsChanged?.();
      onRefresh();
    } catch (err) {
      onNotify(`Notice: ${failureText(err, "This guest was not moved off the waitlist")}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handlePairRoommates = async (tripA: string, tripB: string) => {
    if (!tripA || !tripB || tripA === tripB) {
      onNotify("Notice: Choose two different guests to share a room.");
      return;
    }
    setBusyAction("pair_roommates");
    try {
      const res = await pairCohortRoommates(retreat.slug, {
        primary_trip_id: tripA,
        secondary_trip_id: tripB,
        shared_room_tier: "Shared Double-Occupancy Oceanfront Suite",
        split_folio_evenly: rmSplitEvenly,
      });
      notifyDraftUpdate(
        `Paired ${res.paired.join(" & ")} in ${res.room_tier}${res.split_folio_evenly ? " (bill split 50/50)" : ""}. ${res.draft_ids.length === 2 ? "An introduction email for each guest is" : "The introduction email is"} waiting for approval.`
      );
      setRmGuestA("");
      setRmGuestB("");
      onRefresh();
    } catch (err) {
      onNotify(`Notice: ${failureText(err, "The roommates were not paired")}`);
    } finally {
      setBusyAction(null);
    }
  };

  const notifyDraftUpdate = (msg: string) => {
    onNotify(msg);
    window.dispatchEvent(new Event("drafts-updated"));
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
    const confirmed = await askToConfirm({
      title: `Split ${trip.client_name}'s booking in half?`,
      body:
        `${companion} (${companionEmail}) will share it. Each of them will owe ${usd(trip.total_investment / 2)} ` +
        `of the ${usd(trip.total_investment)}. No payment is recorded.`,
      confirmLabel: "Split 50/50",
    });
    if (!confirmed) return;
    setBusyAction("pair_split");
    try {
      const res = await splitCrmTrip(trip.id, {
        companion_name: companion,
        companion_email: companionEmail,
        expected_total: trip.total_investment,
      });
      setPairingPrimaryTripId("");
      setPairingCompanionName("");
      setPairingCompanionEmail("");
      notifyDraftUpdate(res.summary);
      onRefresh();
    } catch (err) {
      onNotify(`Notice: ${failureText(err, "The booking was not split")}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleLoadDietaryManifest = async () => {
    setBusyAction("manifest");
    try {
      const manifest = await fetchSanctuaryDietaryManifest(retreat.slug);
      if (!isOpen.current) return; // staff moved on to another retreat
      setDietaryManifest(manifest);
      onNotify(`Loaded diets and allergies for ${manifest.total_guests} guests.`);
    } catch (err) {
      if (isOpen.current) onNotify(`Notice: ${failureText(err, "The diets and allergies could not be loaded")}`);
    } finally {
      setBusyAction(null);
    }
  };

  const bookSessionFor = (tripId: string) => {
    setSessionGuestId(tripId);
    document.getElementById("session-scheduler")?.scrollIntoView({ behavior: "smooth", block: "center" });
  };

  return (
    <>
      <AskBox
        label="Ask Kai about this retreat"
        placeholder="For example: Who has not signed the waiver?"
        examples={["Who is missing a flight?", "Who has allergies?", "Who still owes money?", "How many places are left?"]}
        retreatSlug={retreat.slug}
      />
      {/* 2. Master Cohort Command & Manifest Header */}
      <div className="bg-white p-5 rounded-xl border border-[#E5DDD0] shadow-xs space-y-5">
        <div className="flex flex-col md:flex-row md:items-center justify-between gap-3 border-b border-[#E5DDD0] pb-4">
          <div>
            <div className="flex items-center space-x-2">
              <span className="px-2 py-0.5 text-[10px] font-mono uppercase font-bold bg-[#C07D63]/15 text-[#C07D63] border border-[#C07D63]/30 rounded">
                Retreat
              </span>
              <h2 className="font-serif text-xl font-bold text-[#2D3E35]">
                {retreat.title}
              </h2>
            </div>
            <p className="text-xs text-[#5C6B5E] mt-1">
              {retreat.location} &middot; {retreat.dates} &middot;{" "}
              <strong>{cohortTrips.length}</strong> guests &middot; {placesTaken} of{" "}
              {retreat.capacity} places taken
              {placesTaken > cohortTrips.length &&
                ` (${placesTaken - cohortTrips.length} by website bookings without a trip)`}
              {canChangeCapacity && capacityInput === null && (
                <button
                  type="button"
                  onClick={() => setCapacityInput(String(retreat.capacity))}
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
                    disabled={!capacityIsValid || newCapacity === retreat.capacity || busyAction !== null}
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
                  title: retreat.title,
                  dates: retreat.dates,
                  location: retreat.location,
                  capacity: retreat.capacity,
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
              title="Print the room and guest list"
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
                <span>Waitlist ({waitlistTrips.length})</span>
              </div>
              <span className="text-[10px] font-mono px-2 py-0.5 rounded-full bg-white border border-[#E5DDD0] text-[#5C6B5E]">
                {placesOpen} open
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
                    Offer a place (48 hours)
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
                <span>Guests travelling alone ({soloGuests.length})</span>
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
              <span>Guests and rooms ({cohortTrips.length})</span>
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
                  Rooms and roommates
                </button>
              </div>
            </div>
          </div>

          {rosterViewMode === "suite_board" && (
            <div className="mb-4 p-4 rounded-xl bg-[#FAF7F2] border border-[#E5DDD0] space-y-3 animate-in fade-in text-xs">
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 border-b border-[#E5DDD0] pb-2.5">
                <div>
                  <span className="text-[10px] font-mono uppercase font-bold text-[#C07D63] block">
                    Share a room
                  </span>
                  <div className="font-serif font-bold text-sm text-[#2D3E35]">
                    Add a roommate and split the bill 50/50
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
                No guests in this retreat yet
              </div>
              <p className="text-xs text-[#5C6B5E]">
                Use New Booking at the top of the page to add a guest to {retreat.title}.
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
                            title="Open this guest"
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
                        title="Open this booking"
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
                      onClick={() => bookSessionFor(trip.id)}
                      className="px-2 py-0.5 rounded text-[11px] font-semibold bg-white hover:bg-[#2D3E35] text-[#2D3E35] hover:text-[#FAF7F2] border border-[#E5DDD0] transition-colors cursor-pointer flex items-center space-x-1"
                      title="Book a 1:1 session"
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

      <SessionScheduler
        retreat={retreat}
        guests={cohortTrips}
        guestId={sessionGuestId}
        onGuestChange={setSessionGuestId}
        onBooked={notifyDraftUpdate}
        onNotify={onNotify}
      />
    </>
  );
}

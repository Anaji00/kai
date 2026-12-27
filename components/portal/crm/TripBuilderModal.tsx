"use client";

import React, { useEffect, useState } from "react";
import { AlertCircle, CheckCircle2, Compass, Copy, ExternalLink, FileText, Plane, Plus, Sparkles, Trash2, X } from "lucide-react";
import SomaticActivityBlockLibrary, { CuratedActivityBlock } from "./SomaticActivityBlockLibrary";
import type { ConfirmationDetails } from "./PasteConfirmationModal";
import {
  CRMClientItem,
  CRMCohortItem,
  CRMTripDetailResponse,
  createCrmTrip,
  updateCrmTripItinerary,
} from "@/lib/sidecar-api";
import { realEmail, sameSlug, tripStatusLabel, usd } from "@/lib/crm-display";

/** The full trip record. The trip list leaves out the itinerary, and saving without it would erase the guest's schedule. */
export type EditableTrip = CRMTripDetailResponse["trip"];

interface TripBuilderModalProps {
  isOpen: boolean;
  onClose: () => void;
  onSuccess: (message: string) => void;
  clients: CRMClientItem[];
  cohorts: CRMCohortItem[];
  tripToEdit?: EditableTrip | null;
  preselectedClientId?: string;
}

interface ItineraryBlockItem {
  day: number;
  time: string;
  title: string;
  description: string;
  activity_type?: string;
}

const STATUS_OPTIONS = [
  "INQUIRY",
  "PROPOSED_ITINERARY",
  "PROPOSAL_SIGNED",
  "DEPOSIT_PAID",
  "CONFIRMED",
  "WAITLIST",
  "IN_PROGRESS",
  "COMPLETED",
  "MEDICAL_FREEZE",
  "FORCE_MAJEURE_POSTPONED",
  "CANCELLED",
];

const ACTIVITY_TYPES = [
  { value: "somatic_wellness", label: "Yoga, Breathwork & Sound Bath" },
  { value: "lodging_sanctuary", label: "Hotel & Resort Stay" },
  { value: "aviation_arrival", label: "Flights & Airfare" },
  { value: "ground_chauffeur", label: "Airport Transfer" },
  { value: "blue_zone_dining", label: "Group Dining & Excursions" },
  { value: "clinical_screening", label: "Wellness & Dietary Check" },
  { value: "custom", label: "Custom Activity" },
];

const DAY_TEMPLATES: Array<{ label: string; block: Omit<ItineraryBlockItem, "day"> }> = [
  {
    label: "Arrival day",
    block: {
      time: "14:00 - 18:30",
      title: "Arrival, Airport Transfer & Sunset Sound Bath",
      description: "Private airport transfer, resort check-in, welcome drink, and evening oceanfront sound bath.",
      activity_type: "aviation_arrival",
    },
  },
  {
    label: "Retreat day",
    block: {
      time: "08:00 - 13:00",
      title: "Sunrise Yoga, Group Brunch & Excursion",
      description: "Morning yoga and breathwork, group brunch, and afternoon coastal excursion or spa time.",
      activity_type: "somatic_wellness",
    },
  },
  {
    label: "Departure day",
    block: {
      time: "09:00 - 12:30",
      title: "Closing Gratitude Circle & Airport Transfer",
      description: "Morning reflection circle, farewell brunch, and private transfer to the airport.",
      activity_type: "ground_chauffeur",
    },
  },
];

const FIELD = "w-full px-3 py-2 rounded-lg bg-[#FAF7F2] border border-[#E5DDD0] text-[#2D3E35] focus:outline-none focus:border-[#2D3E35]";
const LABEL = "block text-[11px] font-semibold text-[#5C6B5E] mb-1";
const CARD = "bg-white p-4 rounded-xl border border-[#E5DDD0] space-y-4";
const HEADING = "text-xs font-bold text-[#2D3E35]";

const nextDay = (blocks: ItineraryBlockItem[]) => Math.max(0, ...blocks.map((b) => Number(b.day) || 0)) + 1;

export default function TripBuilderModal(props: TripBuilderModalProps) {
  if (!props.isOpen) return null;
  // Mounted fresh for each booking, so a background refresh of the guest list can't reset what staff are typing.
  return <TripForm key={props.tripToEdit?.id || "new"} {...props} />;
}

function TripForm({ onClose, onSuccess, clients, cohorts, tripToEdit, preselectedClientId }: TripBuilderModalProps) {
  const savedFlight = tripToEdit?.smart_flight || {};
  const savedBlocks = (tripToEdit?.itinerary_blocks || []) as unknown as ItineraryBlockItem[];

  const [selectedClientId, setSelectedClientId] = useState(preselectedClientId || "");
  const [newGuestName, setNewGuestName] = useState("");
  const [newGuestEmail, setNewGuestEmail] = useState("");

  const [retreatSlug, setRetreatSlug] = useState(tripToEdit?.sanctuary_slug || "");
  const [dates, setDates] = useState(tripToEdit?.dates || "");
  const [roomTier, setRoomTier] = useState(tripToEdit?.room_tier || "");
  const [totalText, setTotalText] = useState(tripToEdit?.total_investment ? String(tripToEdit.total_investment) : "");
  const savedStatus = tripToEdit?.status === "IN_RETREAT" ? "IN_PROGRESS" : tripToEdit?.status || "PROPOSED_ITINERARY";
  const [status, setStatus] = useState(savedStatus);

  const hadFlight = Boolean(savedFlight.airline || savedFlight.flight_number);
  const [hasFlight, setHasFlight] = useState(hadFlight);
  const [airline, setAirline] = useState<string>(savedFlight.airline || "");
  const [flightNumber, setFlightNumber] = useState<string>(savedFlight.flight_number || "");
  const [arrivalAirport, setArrivalAirport] = useState<string>(savedFlight.arrival_airport || "");
  const [arrivalTime, setArrivalTime] = useState<string>(savedFlight.arrival_time || "");
  const [isLieFlat, setIsLieFlat] = useState(Boolean(savedFlight.lie_flat_confirmed));

  const [blocks, setBlocks] = useState<ItineraryBlockItem[]>(savedBlocks);
  const [showItinerary, setShowItinerary] = useState(false);
  const [isLibraryOpen, setIsLibraryOpen] = useState(false);
  const [copiedLink, setCopiedLink] = useState(false);
  const [saving, setSaving] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      if (isLibraryOpen) setIsLibraryOpen(false);
      else onClose();
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [isLibraryOpen, onClose]);

  const cohort = cohorts.find((c) => sameSlug(c.slug, retreatSlug));
  const roomTiers = cohort?.room_tiers || [];
  const listPrice = roomTiers.find((tier) => tier.name === roomTier)?.price || 0;
  const total = Number(totalText || 0);

  const chooseRetreat = (slug: string) => {
    const next = cohorts.find((c) => c.slug === slug);
    setRetreatSlug(slug);
    if (next) {
      setDates(next.dates);
      if (!flightNumber) setArrivalAirport(next.gateway_airport || "");
    }
  };

  const addBlock = (block: Omit<ItineraryBlockItem, "day">) => {
    setBlocks((prev) => [...prev, { ...block, day: nextDay(prev) }]);
  };

  const changeBlock = (index: number, change: Partial<ItineraryBlockItem>) => {
    setBlocks((prev) => prev.map((block, i) => (i === index ? { ...block, ...change } : block)));
  };

  const insertCuratedBlock = ({ title, time, description, activity_type }: CuratedActivityBlock) => {
    addBlock({ title, time, description, activity_type });
  };

  /** On a saved booking a voucher only fills what is empty: its price may be for the flight or the room alone. */
  const applyConfirmation = (found: ConfirmationDetails) => {
    if (!tripToEdit && (found.guestName || found.email)) {
      const name = found.guestName.trim().toLowerCase();
      const email = found.email.trim().toLowerCase();
      const byEmail = clients.filter((c) => email && (c.email || "").toLowerCase() === email);
      const matches = byEmail.length > 0 ? byEmail : clients.filter((c) => !email && c.full_name.trim().toLowerCase() === name);
      if (matches.length === 1) {
        setSelectedClientId(matches[0].id);
      } else {
        setSelectedClientId("NEW");
        setNewGuestName(found.guestName.trim());
        setNewGuestEmail(email);
      }
    }
    if (!tripToEdit && found.retreatSlug) chooseRetreat(found.retreatSlug);
    if (found.dates && (!tripToEdit || !dates.trim())) setDates(found.dates);
    if (found.roomTier && (!tripToEdit || !roomTier.trim())) setRoomTier(found.roomTier);
    if (found.total && (!tripToEdit || !(total > 0))) setTotalText(found.total);
    // A saved booking keeps the flight it has. The pasted one is only used when there is none.
    const keepFlight = tripToEdit && hasFlight && (airline.trim() || flightNumber.trim());
    if ((found.flightNumber || found.airline) && !keepFlight) {
      setHasFlight(true);
      if (found.airline) setAirline(found.airline);
      if (found.flightNumber) setFlightNumber(found.flightNumber);
      if (found.arrivalAirport) setArrivalAirport(found.arrivalAirport);
      if (found.arrivalTime) setArrivalTime(found.arrivalTime);
      setIsLieFlat(found.isLieFlat);
    }
    setBlocks((prev) => [...prev, ...found.blocks]);
  };

  /** The saved flight with this form's fields on top, so a confirmation code entered elsewhere survives. */
  const buildFlight = (): Record<string, unknown> => {
    if (!hasFlight) {
      return savedFlight.vax_reservation_number ? { vax_reservation_number: savedFlight.vax_reservation_number } : {};
    }
    return {
      ...savedFlight,
      airline: airline.trim(),
      flight_number: flightNumber.trim(),
      arrival_airport: arrivalAirport.trim().toUpperCase(),
      arrival_time: arrivalTime.trim(),
      lie_flat_confirmed: isLieFlat,
    };
  };

  const saveExisting = async (trip: EditableTrip) => {
    const flight = buildFlight();
    const flightChanged =
      hasFlight !== hadFlight ||
      (hasFlight &&
        (airline !== (savedFlight.airline || "") ||
          flightNumber !== (savedFlight.flight_number || "") ||
          arrivalAirport !== (savedFlight.arrival_airport || "") ||
          arrivalTime !== (savedFlight.arrival_time || "") ||
          isLieFlat !== Boolean(savedFlight.lie_flat_confirmed)));
    const changes: Parameters<typeof updateCrmTripItinerary>[1] = {
      ...(blocks !== savedBlocks ? { itinerary_blocks: blocks } : {}),
      ...(status !== savedStatus ? { status } : {}),
      ...(dates.trim() !== trip.dates ? { dates: dates.trim() } : {}),
      ...(roomTier.trim() !== trip.room_tier ? { room_tier: roomTier.trim() } : {}),
      ...(total !== trip.total_investment ? { total_investment: total } : {}),
      ...(flightChanged ? { smart_flight: flight } : {}),
    };
    if (Object.keys(changes).length === 0) return "No changes to save.";
    await updateCrmTripItinerary(trip.id, changes);
    return `Saved ${trip.client_name}'s booking.`;
  };

  const saveNew = async () => {
    let guest: { id?: string; name: string; email: string };
    if (selectedClientId === "NEW") {
      const email = newGuestEmail.trim().toLowerCase();
      if (!newGuestName.trim() || !email) throw new Error("Enter the new guest's name and email.");
      const known = clients.find((c) => (c.email || "").toLowerCase() === email);
      if (known) throw new Error(`${known.full_name} already uses ${email}. Pick them from the guest list instead.`);
      guest = { name: newGuestName.trim(), email };
    } else {
      const selected = clients.find((c) => c.id === selectedClientId);
      if (!selected) throw new Error("Choose a guest first.");
      guest = { id: selected.id, name: selected.full_name, email: selected.email };
    }
    if (!retreatSlug) throw new Error("Choose a retreat.");
    await createCrmTrip({
      client_id: guest.id,
      client_name: guest.name,
      client_email: guest.email,
      sanctuary_slug: retreatSlug,
      title: cohort?.title || "Custom trip",
      dates: dates.trim(),
      room_tier: roomTier.trim(),
      total_investment: total,
      currency: "USD",
      ...(hasFlight ? { smart_flight: buildFlight() } : {}),
      itinerary_blocks: blocks,
    });
    return `Created ${guest.name}'s booking for ${usd(total)}. Nothing is recorded as paid yet.`;
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorMsg(null);
    if (!(total > 0)) {
      setErrorMsg("Enter the total price.");
      return;
    }
    setSaving(true);
    try {
      onSuccess(tripToEdit ? await saveExisting(tripToEdit) : await saveNew());
      onClose();
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : "The booking was not saved. Try again.");
    } finally {
      setSaving(false);
    }
  };

  const guestPortalPath = `/my-retreat?ref=${tripToEdit?.crm_trip_id || ""}`;
  const statusOptions = STATUS_OPTIONS.includes(status) ? STATUS_OPTIONS : [status, ...STATUS_OPTIONS];

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="trip-form-title"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
      className="fixed inset-0 z-50 flex items-center justify-center p-2 sm:p-4 bg-black/60 backdrop-blur-sm animate-in fade-in"
    >
      <div className="bg-[#FAF7F2] text-[#2D3E35] w-full max-w-4xl rounded-2xl border border-[#E5DDD0] shadow-2xl overflow-hidden flex flex-col max-h-[94vh]">
        <div className="px-4 sm:px-6 py-4 bg-white border-b border-[#E5DDD0] flex items-center justify-between gap-3">
          <div className="flex items-center gap-2.5 min-w-0">
            <span className="p-2 rounded-lg bg-[#2D3E35] text-[#FAF7F2] shrink-0">
              <Compass className="w-5 h-5" />
            </span>
            <div className="min-w-0">
              <h2 id="trip-form-title" className="font-serif text-lg font-bold truncate">
                {tripToEdit ? `${tripToEdit.client_name}'s booking` : "New booking"}
              </h2>
              <p className="text-xs text-[#5C6B5E] truncate">
                {tripToEdit ? tripToEdit.title : "Choose the guest, the retreat and the price."}
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2 shrink-0">
            {!tripToEdit && (
              <button
                type="button"
                onClick={() => {
                  onClose();
                  window.dispatchEvent(new CustomEvent("kai:vax:open"));
                }}
                className="px-3 py-1.5 rounded-lg bg-[#2D3E35] text-[#FAF7F2] hover:bg-[#1E2B24] text-xs font-semibold flex items-center gap-1.5 transition-colors cursor-pointer"
              >
                <Plane className="w-3.5 h-3.5 text-[#C07D63]" />
                <span>Paste confirmation</span>
              </button>
            )}
            <button
              type="button"
              onClick={onClose}
              aria-label="Close"
              className="p-1.5 rounded-lg text-[#5C6B5E] hover:text-[#2D3E35] hover:bg-[#F2ECE4] transition-colors cursor-pointer"
            >
              <X className="w-5 h-5" />
            </button>
          </div>
        </div>

        <form onSubmit={handleSubmit} className="flex-1 flex flex-col min-h-0 text-xs">
          <div className="flex-1 overflow-y-auto p-4 sm:p-6 space-y-5">
            {!tripToEdit && (
              <div className={CARD}>
                <span className={HEADING}>Guest</span>
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                  <label className="block">
                    <span className={LABEL}>Guest</span>
                    <select value={selectedClientId} onChange={(e) => setSelectedClientId(e.target.value)} className={FIELD} required>
                      <option value="">Choose a guest</option>
                      <option value="NEW">+ New guest</option>
                      {clients.map((c) => (
                        <option key={c.id} value={c.id}>
                          {c.full_name} ({realEmail(c.email) || "no email on file"})
                        </option>
                      ))}
                    </select>
                  </label>
                  {selectedClientId === "NEW" && (
                    <>
                      <label className="block">
                        <span className={LABEL}>Name</span>
                        <input type="text" value={newGuestName} onChange={(e) => setNewGuestName(e.target.value)} className={FIELD} required />
                      </label>
                      <label className="block">
                        <span className={LABEL}>Email</span>
                        <input type="email" value={newGuestEmail} onChange={(e) => setNewGuestEmail(e.target.value)} className={FIELD} required />
                      </label>
                    </>
                  )}
                </div>
              </div>
            )}

            <div className={CARD}>
              <div className="flex items-center justify-between">
                <span className={HEADING}>Retreat and price</span>
                {tripToEdit && <span className="font-mono text-[10px] text-[#5C6B5E]">Ref: {tripToEdit.crm_trip_id}</span>}
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                {tripToEdit ? (
                  <label className="block">
                    <span className={LABEL}>Status</span>
                    <select value={status} onChange={(e) => setStatus(e.target.value)} className={`${FIELD} font-semibold`}>
                      {statusOptions.map((code) => (
                        <option key={code} value={code}>
                          {tripStatusLabel(code)}
                        </option>
                      ))}
                    </select>
                  </label>
                ) : (
                  <label className="block">
                    <span className={LABEL}>Retreat</span>
                    <select value={retreatSlug} onChange={(e) => chooseRetreat(e.target.value)} className={FIELD} required>
                      <option value="">Choose a retreat</option>
                      {cohorts.map((c) => (
                        <option key={c.slug} value={c.slug}>
                          {c.title}
                        </option>
                      ))}
                      <option value="custom">Custom trip</option>
                    </select>
                  </label>
                )}
                <label className="block">
                  <span className={LABEL}>Dates</span>
                  <input type="text" value={dates} onChange={(e) => setDates(e.target.value)} placeholder="Apr 1–5, 2027" className={FIELD} required />
                </label>
                <label className="block">
                  <span className={LABEL}>Room</span>
                  <input type="text" list="trip-form-rooms" value={roomTier} onChange={(e) => setRoomTier(e.target.value)} className={FIELD} required />
                  <datalist id="trip-form-rooms">
                    {roomTiers.map((tier) => (
                      <option key={tier.name} value={tier.name} />
                    ))}
                  </datalist>
                </label>
                <label className="block">
                  <span className={LABEL}>Total price (USD)</span>
                  <input
                    type="number"
                    min="1"
                    step="0.01"
                    value={totalText}
                    onChange={(e) => setTotalText(e.target.value)}
                    className={`${FIELD} font-mono`}
                    required
                  />
                </label>
              </div>
              {!tripToEdit && listPrice > 0 && total !== listPrice && (
                <button type="button" onClick={() => setTotalText(String(listPrice))} className="font-semibold text-[#2D3E35] underline cursor-pointer">
                  Use the {usd(listPrice)} list price for this room
                </button>
              )}
              {!tripToEdit && total > 0 && (
                <p className="text-[#5C6B5E]">
                  Deposit {usd(Math.round(total * 30) / 100)} (30%), then {usd(Math.round(total * 70) / 100)}. Record payments in Billing.
                </p>
              )}
              {tripToEdit && status === "CANCELLED" && savedStatus !== "CANCELLED" && (
                <p className="text-amber-900">If this guest has paid, cancel from Billing so the refund policy is applied.</p>
              )}
            </div>

            <div className={CARD}>
              <div className="flex items-center justify-between">
                <span className={`${HEADING} flex items-center gap-2`}>
                  <Plane className="w-4 h-4 text-blue-700" /> Flight
                </span>
                <label className="flex items-center gap-2 cursor-pointer">
                  <input type="checkbox" checked={hasFlight} onChange={(e) => setHasFlight(e.target.checked)} />
                  <span className="text-[#5C6B5E] font-medium">Flight booked</span>
                </label>
              </div>
              {hasFlight ? (
                <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                  <label className="block">
                    <span className={LABEL}>Airline</span>
                    <input type="text" value={airline} onChange={(e) => setAirline(e.target.value)} className={FIELD} />
                  </label>
                  <label className="block">
                    <span className={LABEL}>Flight number</span>
                    <input type="text" value={flightNumber} onChange={(e) => setFlightNumber(e.target.value)} className={`${FIELD} font-mono`} required />
                  </label>
                  <label className="block">
                    <span className={LABEL}>Arrival airport</span>
                    <input type="text" value={arrivalAirport} onChange={(e) => setArrivalAirport(e.target.value)} className={`${FIELD} font-mono`} />
                  </label>
                  <label className="block">
                    <span className={LABEL}>Arrival time</span>
                    <input type="text" value={arrivalTime} onChange={(e) => setArrivalTime(e.target.value)} placeholder="14:20" className={FIELD} />
                  </label>
                  <label className="col-span-2 sm:col-span-4 flex items-center gap-2 cursor-pointer text-[#5C6B5E]">
                    <input type="checkbox" checked={isLieFlat} onChange={(e) => setIsLieFlat(e.target.checked)} />
                    Lie-flat seat confirmed
                  </label>
                </div>
              ) : (
                <p className="text-[#5C6B5E]">No flight on file. The roster lists this guest under missing flights.</p>
              )}
            </div>

            <div className={CARD}>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className={`${HEADING} flex items-center gap-2`}>
                  <FileText className="w-4 h-4 text-emerald-700" /> Itinerary ({blocks.length} {blocks.length === 1 ? "entry" : "entries"})
                </span>
                <button
                  type="button"
                  onClick={() => setShowItinerary((shown) => !shown)}
                  aria-expanded={showItinerary}
                  className="px-2.5 py-1 font-semibold bg-[#FAF7F2] hover:bg-[#F2ECE4] border border-[#E5DDD0] rounded-lg transition-colors cursor-pointer"
                >
                  {showItinerary ? "Hide" : blocks.length > 0 ? "Edit itinerary" : "Add itinerary"}
                </button>
              </div>

              {showItinerary && (
                <div className="space-y-3">
                  <div className="flex items-center gap-1.5 flex-wrap">
                    {DAY_TEMPLATES.map(({ label, block }) => (
                      <button
                        key={label}
                        type="button"
                        onClick={() => addBlock(block)}
                        className="px-2.5 py-1 rounded-md text-[11px] font-semibold bg-[#FAF7F2] border border-[#E5DDD0] hover:bg-[#F2ECE4] transition-colors cursor-pointer"
                      >
                        + {label}
                      </button>
                    ))}
                    <button
                      type="button"
                      onClick={() => addBlock({ time: "", title: "", description: "", activity_type: "custom" })}
                      className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md text-[11px] font-semibold bg-[#FAF7F2] border border-[#E5DDD0] hover:bg-[#F2ECE4] cursor-pointer"
                    >
                      <Plus className="w-3 h-3" /> Blank entry
                    </button>
                    <button
                      type="button"
                      onClick={() => setIsLibraryOpen(true)}
                      className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md text-[11px] font-semibold text-emerald-800 bg-emerald-50 hover:bg-emerald-100 border border-emerald-300 cursor-pointer"
                    >
                      <Sparkles className="w-3 h-3" /> Activity library
                    </button>
                    <button
                      type="button"
                      onClick={() => window.dispatchEvent(new CustomEvent("kai:vax:open", { detail: { onUse: applyConfirmation } }))}
                      className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md text-[11px] font-semibold bg-[#FAF7F2] border border-[#E5DDD0] hover:bg-[#F2ECE4] cursor-pointer"
                    >
                      <FileText className="w-3 h-3 text-[#C07D63]" /> Paste confirmation
                    </button>
                  </div>

                  {blocks.map((block, idx) => (
                    <div key={idx} className="p-3 rounded-xl bg-[#FAF7F2] border border-[#E5DDD0] space-y-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <label className="flex items-center gap-1 font-semibold">
                          Day
                          <input
                            type="number"
                            min="1"
                            value={block.day ?? ""}
                            onChange={(e) => changeBlock(idx, { day: Number(e.target.value) })}
                            className="w-14 px-2 py-1 bg-white rounded border border-[#E5DDD0]"
                          />
                        </label>
                        <input
                          type="text"
                          value={block.title || ""}
                          aria-label="Title"
                          onChange={(e) => changeBlock(idx, { title: e.target.value })}
                          placeholder="Title"
                          className="flex-1 min-w-40 px-2.5 py-1 font-semibold bg-white rounded border border-[#E5DDD0]"
                          required
                        />
                        <input
                          type="text"
                          value={block.time || ""}
                          aria-label="Time"
                          onChange={(e) => changeBlock(idx, { time: e.target.value })}
                          placeholder="Time"
                          className="w-32 px-2 py-1 bg-white rounded border border-[#E5DDD0]"
                        />
                        <button
                          type="button"
                          onClick={() => setBlocks((prev) => prev.filter((_, i) => i !== idx))}
                          aria-label={`Remove ${block.title || "entry"}`}
                          className="p-1 text-[#5C6B5E] hover:text-rose-600 cursor-pointer"
                        >
                          <Trash2 className="w-4 h-4" />
                        </button>
                      </div>
                      <select
                        value={block.activity_type || "custom"}
                        aria-label="Type of activity"
                        onChange={(e) => changeBlock(idx, { activity_type: e.target.value })}
                        className="text-[11px] px-2 py-1 rounded border border-[#E5DDD0] bg-white"
                      >
                        {!ACTIVITY_TYPES.some((t) => t.value === (block.activity_type || "custom")) && (
                          <option value={block.activity_type}>{block.activity_type}</option>
                        )}
                        {ACTIVITY_TYPES.map((t) => (
                          <option key={t.value} value={t.value}>
                            {t.label}
                          </option>
                        ))}
                      </select>
                      <textarea
                        value={block.description || ""}
                        aria-label="Description"
                        onChange={(e) => changeBlock(idx, { description: e.target.value })}
                        rows={2}
                        placeholder="What the guest should know"
                        className="w-full px-2.5 py-1 bg-white rounded border border-[#E5DDD0]"
                      />
                    </div>
                  ))}
                </div>
              )}
            </div>

            {tripToEdit && (
              <div className={CARD}>
                <span className={HEADING}>Guest&apos;s link to this booking</span>
                <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                  <span className="font-mono text-[#5C6B5E] truncate">{guestPortalPath}</span>
                  <div className="flex items-center gap-2 shrink-0">
                    <button
                      type="button"
                      onClick={() => {
                        navigator.clipboard
                          .writeText(`${window.location.origin}${guestPortalPath}`)
                          .then(() => {
                            setCopiedLink(true);
                            setTimeout(() => setCopiedLink(false), 2000);
                          })
                          .catch(() => setErrorMsg("The browser blocked the clipboard. Open the link and copy it from there."));
                      }}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 font-semibold bg-[#2D3E35] text-[#FAF7F2] hover:bg-[#1f2c25] rounded-lg transition-colors cursor-pointer"
                    >
                      <Copy className="w-3.5 h-3.5" /> {copiedLink ? "Copied" : "Copy link"}
                    </button>
                    <a
                      href={guestPortalPath}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 font-semibold bg-[#FAF7F2] hover:bg-[#F2ECE4] border border-[#E5DDD0] rounded-lg transition-colors"
                    >
                      <ExternalLink className="w-3.5 h-3.5" /> Open
                    </a>
                  </div>
                </div>
              </div>
            )}
          </div>

          <div className="px-4 sm:px-6 py-3 bg-white border-t border-[#E5DDD0] flex flex-wrap items-center justify-end gap-3">
            {errorMsg && (
              <div role="alert" className="flex-1 min-w-52 text-rose-800 flex items-center gap-2">
                <AlertCircle className="w-4 h-4 shrink-0" />
                <span>{errorMsg}</span>
              </div>
            )}
            <button type="button" onClick={onClose} disabled={saving} className="px-4 py-2 font-semibold text-[#5C6B5E] hover:text-[#2D3E35] cursor-pointer">
              Cancel
            </button>
            <button
              type="submit"
              disabled={saving}
              className="px-5 py-2.5 rounded-lg bg-[#2D3E35] hover:bg-[#1f2c25] disabled:opacity-60 text-[#FAF7F2] font-bold transition-colors cursor-pointer flex items-center gap-1.5"
            >
              <CheckCircle2 className="w-4 h-4 text-emerald-400" />
              {saving ? "Saving..." : tripToEdit ? "Save changes" : "Create booking"}
            </button>
          </div>
        </form>
      </div>

      <SomaticActivityBlockLibrary isOpen={isLibraryOpen} onClose={() => setIsLibraryOpen(false)} onSelectBlock={insertCuratedBlock} />
    </div>
  );
}

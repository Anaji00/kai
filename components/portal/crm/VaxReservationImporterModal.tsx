"use client";

import React, { useEffect, useState } from "react";
import { AlertCircle, ArrowRight, CheckCircle2, ClipboardPaste, Loader2, X } from "lucide-react";
import {
  CRMClientItem,
  CRMCohortItem,
  createCrmClient,
  createCrmTrip,
  fetchCrmClients,
  fetchCrmCohorts,
  fetchCrmTrips,
  parseSmartPasteText,
  updateCrmClient,
} from "@/lib/sidecar-api";
import { DIET_UNKNOWN, sameSlug, usd } from "@/lib/crm-display";

interface BookingDraft {
  guestName: string;
  email: string;
  phone: string;
  diet: string;
  companionName: string;
  companionEmail: string;
  retreatSlug: string;
  dates: string;
  roomTier: string;
  total: string;
  paid: string;
  airline: string;
  flightNumber: string;
  originAirport: string;
  arrivalAirport: string;
  reservationNumber: string;
}

type DraftField = keyof BookingDraft;

const REQUIRED: Array<[DraftField, string]> = [
  ["guestName", "guest name"],
  ["email", "guest email"],
  ["retreatSlug", "retreat"],
  ["dates", "dates"],
  ["total", "package total"],
];

const amountText = (value: number) => (value > 0 ? String(value) : "");

/** The one retreat whose town the text names. Two matches are left for a person to settle. */
function retreatNamedIn(text: string, cohorts: CRMCohortItem[]): CRMCohortItem | undefined {
  const lower = text.toLowerCase();
  const named = cohorts.filter((c) => {
    const town = (c.destination || "").split(",")[0].trim().toLowerCase();
    return town.length > 3 && lower.includes(town);
  });
  return named.length === 1 ? named[0] : undefined;
}

function draftFromText(text: string, cohorts: CRMCohortItem[]): BookingDraft {
  const found = parseSmartPasteText(text);
  const cohort = cohorts.find((c) => sameSlug(c.slug, found.sanctuary_slug)) || retreatNamedIn(text, cohorts);
  return {
    guestName: found.guest_name,
    email: found.email,
    phone: found.phone,
    diet: found.dietary_requirements,
    companionName: found.companion_name || "",
    companionEmail: "",
    retreatSlug: cohort?.slug || "",
    dates: found.dates || cohort?.dates || "",
    roomTier: found.room_tier,
    total: amountText(found.total_investment),
    paid: amountText(found.deposit_paid),
    airline: found.airline,
    flightNumber: found.flight_number,
    originAirport: found.origin_airport,
    arrivalAirport: found.arrival_airport,
    reservationNumber: found.vax_reservation_number || "",
  };
}

/** Finds the guest by email and fills only what their profile is missing, or adds them. */
async function saveTraveler(
  directory: CRMClientItem[],
  traveler: { name: string; email: string; phone?: string; diet?: string }
): Promise<{ id: string; full_name: string }> {
  const email = traveler.email.trim().toLowerCase();
  const existing = directory.find((c) => (c.email || "").trim().toLowerCase() === email);
  if (existing) {
    const gaps: { phone?: string; dietary_requirements?: string } = {};
    if (traveler.phone && !existing.phone) gaps.phone = traveler.phone;
    if (traveler.diet && !existing.dietary_requirements) gaps.dietary_requirements = traveler.diet;
    if (Object.keys(gaps).length > 0) await updateCrmClient(existing.id, gaps);
    return { id: existing.id, full_name: existing.full_name };
  }
  const { client } = await createCrmClient({
    full_name: traveler.name.trim(),
    email,
    phone: traveler.phone || undefined,
    dietary_requirements: traveler.diet || undefined,
    tags: ["KAI_GUEST", "VAX_PACKAGE"],
    source: "VAX_VACATION_ACCESS",
    create_only: true,
  });
  return { id: client.id, full_name: client.full_name };
}

interface VaxReservationImporterModalProps {
  isOpen: boolean;
  onClose: () => void;
  onImported?: (message: string) => void;
}

export default function VaxReservationImporterModal({ isOpen, onClose, onImported }: VaxReservationImporterModalProps) {
  const [cohorts, setCohorts] = useState<CRMCohortItem[]>([]);
  const [pastedText, setPastedText] = useState("");
  const [draft, setDraft] = useState<BookingDraft | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [savedMessage, setSavedMessage] = useState<string | null>(null);
  const [isSaving, setIsSaving] = useState(false);

  useEffect(() => {
    if (!isOpen) return;
    let current = true;
    fetchCrmCohorts()
      .then((rows) => {
        if (current) setCohorts(rows);
      })
      .catch(() => {
        if (current) setError("Could not load the list of retreats. Close this window and try again.");
      });
    return () => {
      current = false;
    };
  }, [isOpen]);

  const handleClose = () => {
    if (isSaving) return;
    setPastedText("");
    setDraft(null);
    setError(null);
    setSavedMessage(null);
    onClose();
  };

  useEffect(() => {
    if (!isOpen) return;
    const handleKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [isOpen, onClose]);

  if (!isOpen) return null;

  const readText = (text: string) => {
    setSavedMessage(null);
    if (/^[#\sA-Za-z0-9-]{0,24}$/.test(text.trim())) {
      setDraft(null);
      setError(
        "A reservation number alone can't be looked up from here. Open the booking in VAX, copy the whole confirmation page, and paste it."
      );
      return;
    }
    setError(null);
    setDraft(draftFromText(text, cohorts));
  };

  const handlePasteFromClipboard = async () => {
    try {
      const text = (await navigator.clipboard.readText()).trim();
      if (!text) return;
      setPastedText(text);
      readText(text);
    } catch {
      setError("The browser blocked the clipboard. Click in the box and paste with Ctrl+V.");
    }
  };

  const setField = (field: DraftField, value: string) => {
    setDraft((prev) => (prev ? { ...prev, [field]: value } : prev));
  };

  const handleRetreatChange = (slug: string) => {
    const cohort = cohorts.find((c) => c.slug === slug);
    setDraft((prev) => (prev ? { ...prev, retreatSlug: slug, dates: cohort?.dates || prev.dates } : prev));
  };

  const cohort = draft ? cohorts.find((c) => c.slug === draft.retreatSlug) : undefined;
  const total = Number(draft?.total || 0);
  const paid = Number(draft?.paid || 0);

  const findProblem = (booking: BookingDraft): string | null => {
    const missing = REQUIRED.filter(([field]) => !booking[field].trim()).map(([, label]) => label);
    if (missing.length > 0) return `Add the ${missing.join(", ")} before saving.`;
    if (!(total > 0)) return "The package total must be more than $0.";
    if (!(paid >= 0) || paid > total) return "The amount paid can't be more than the package total.";
    if (booking.companionName.trim() && !booking.companionEmail.trim()) {
      return `Add ${booking.companionName.trim()}'s email, or clear the name to save the main guest only.`;
    }
    if (booking.companionEmail.trim().toLowerCase() === booking.email.trim().toLowerCase()) {
      return "The two travelers need different email addresses.";
    }
    return null;
  };

  const handleSave = async () => {
    if (!draft) return;
    const problem = findProblem(draft);
    if (problem) {
      setError(problem);
      return;
    }
    setIsSaving(true);
    setError(null);
    try {
      const [directory, trips] = await Promise.all([fetchCrmClients(), fetchCrmTrips()]);
      const reservationNumber = draft.reservationNumber.trim();
      const alreadySaved =
        reservationNumber &&
        trips.find(
          (t) =>
            t.smart_flight?.vax_reservation_number === reservationNumber || t.title.includes(`VAX #${reservationNumber}`)
        );
      if (alreadySaved) {
        throw new Error(`VAX #${reservationNumber} is already saved for ${alreadySaved.client_name}. Edit that booking instead.`);
      }

      const guest = await saveTraveler(directory, {
        name: draft.guestName,
        email: draft.email,
        phone: draft.phone.trim(),
        diet: draft.diet.trim(),
      });
      if (draft.companionName.trim()) {
        const companion = await saveTraveler(directory, { name: draft.companionName, email: draft.companionEmail });
        await updateCrmClient(guest.id, { companion_id: companion.id, companion_name: companion.full_name });
        await updateCrmClient(companion.id, { companion_id: guest.id, companion_name: guest.full_name });
      }

      const flight = Object.fromEntries(
        Object.entries({
          airline: draft.airline.trim(),
          flight_number: draft.flightNumber.trim(),
          departure_airport: draft.flightNumber.trim() ? draft.originAirport.trim() : "",
          arrival_airport: draft.flightNumber.trim() ? draft.arrivalAirport.trim() : "",
          vax_reservation_number: reservationNumber,
        }).filter(([, value]) => value)
      );
      const retreatTitle = cohort?.title || draft.retreatSlug;
      await createCrmTrip({
        client_id: guest.id,
        client_name: guest.full_name,
        client_email: draft.email.trim().toLowerCase(),
        sanctuary_slug: draft.retreatSlug,
        title: reservationNumber ? `${retreatTitle} (VAX #${reservationNumber})` : retreatTitle,
        dates: draft.dates.trim(),
        room_tier: draft.roomTier.trim() || "To be assigned",
        total_investment: total,
        ...(paid > 0
          ? { initial_amount_paid: paid, transaction_reference: reservationNumber ? `VAX #${reservationNumber}` : undefined }
          : {}),
        currency: "USD",
        smart_flight: flight,
        itinerary_blocks: [],
      });

      const message = `Saved ${guest.full_name}'s booking for ${retreatTitle}: ${usd(total)} total, ${usd(paid)} paid.`;
      setSavedMessage(message);
      setDraft(null);
      setPastedText("");
      window.dispatchEvent(new Event("crm-updated"));
      window.dispatchEvent(new Event("intakes-updated"));
      onImported?.(message);
    } catch (err) {
      setError(err instanceof Error ? err.message : "The booking was not saved. Try again.");
    } finally {
      setIsSaving(false);
    }
  };

  const renderField = (
    field: DraftField,
    label: string,
    options: { type?: string; placeholder?: string; list?: string; wide?: boolean } = {}
  ) => {
    const isRequired = REQUIRED.some(([name]) => name === field);
    const isEmpty = !draft?.[field].trim();
    return (
      <label key={field} className={`block ${options.wide ? "sm:col-span-2" : ""}`}>
        <span className="flex items-center justify-between text-[11px] font-semibold text-[#5C6B5E] mb-1">
          <span>{label}</span>
          {isEmpty && (
            <span className={isRequired ? "text-rose-700" : "font-normal text-amber-800"}>
              {isRequired ? "Needed" : "Not in the text"}
            </span>
          )}
        </span>
        <input
          type={options.type || "text"}
          min={options.type === "number" ? 0 : undefined}
          step={options.type === "number" ? "0.01" : undefined}
          list={options.list}
          value={draft?.[field] || ""}
          placeholder={options.placeholder}
          onChange={(e) => setField(field, e.target.value)}
          className={`w-full px-3 py-2 rounded-lg bg-[#FAF7F2] border text-[#2D3E35] focus:outline-none focus:border-[#2D3E35] ${
            isEmpty && isRequired ? "border-rose-300" : "border-[#E5DDD0]"
          }`}
        />
      </label>
    );
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="paste-booking-title"
      onClick={(e) => {
        if (e.target === e.currentTarget) handleClose();
      }}
      className="fixed inset-0 z-50 flex items-center justify-center p-3 sm:p-4 bg-black/55 backdrop-blur-xs animate-in fade-in"
    >
      <div className="bg-[#FAF7F2] text-[#2D3E35] w-full max-w-3xl rounded-2xl border border-[#E5DDD0] shadow-2xl overflow-hidden flex flex-col max-h-[92vh]">
        <div className="px-5 py-4 bg-white border-b border-[#E5DDD0] flex items-start justify-between gap-3">
          <div>
            <h2 id="paste-booking-title" className="font-serif text-lg font-bold">
              Paste a booking
            </h2>
            <p className="text-xs text-[#5C6B5E]">
              Paste a VAX confirmation, airline email or guest message. Check every field before saving.
            </p>
          </div>
          <button
            type="button"
            onClick={handleClose}
            aria-label="Close"
            className="p-1.5 rounded-lg text-[#5C6B5E] hover:text-[#2D3E35] hover:bg-[#F2ECE4] transition-colors cursor-pointer"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        <div className="p-5 space-y-4 overflow-y-auto flex-1 text-xs">
          <div className="space-y-2">
            <textarea
              rows={draft ? 3 : 7}
              value={pastedText}
              onChange={(e) => setPastedText(e.target.value)}
              aria-label="Booking text"
              placeholder="Copy the full confirmation page (Ctrl+A, Ctrl+C) and paste it here."
              className="w-full p-3 text-xs bg-white border border-[#E5DDD0] rounded-lg focus:outline-none focus:border-[#2D3E35]"
            />
            <div className="flex flex-wrap justify-end gap-2">
              <button
                type="button"
                onClick={handlePasteFromClipboard}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 font-semibold bg-white hover:bg-[#F2ECE4] border border-[#E5DDD0] rounded-lg transition-colors cursor-pointer"
              >
                <ClipboardPaste className="w-3.5 h-3.5 text-[#C07D63]" />
                Paste from clipboard
              </button>
              <button
                type="button"
                onClick={() => readText(pastedText)}
                disabled={!pastedText.trim()}
                className="inline-flex items-center gap-1.5 px-4 py-1.5 font-bold text-[#FAF7F2] bg-[#2D3E35] hover:bg-[#1F2C25] disabled:opacity-50 rounded-lg transition-colors cursor-pointer"
              >
                {draft ? "Read again" : "Read booking"}
                <ArrowRight className="w-3.5 h-3.5" />
              </button>
            </div>
          </div>

          {error && (
            <div role="alert" className="p-3 rounded-lg bg-rose-50 border border-rose-200 text-rose-900 flex items-start gap-2">
              <AlertCircle className="w-4 h-4 shrink-0" />
              <span>{error}</span>
            </div>
          )}
          {savedMessage && (
            <div role="status" className="p-3 rounded-lg bg-emerald-50 border border-emerald-300 text-emerald-950 flex items-start gap-2">
              <CheckCircle2 className="w-4 h-4 text-emerald-700 shrink-0" />
              <span>{savedMessage}</span>
            </div>
          )}

          {draft && (
            <>
              <fieldset className="bg-white p-4 rounded-xl border border-[#E5DDD0] grid grid-cols-1 sm:grid-cols-2 gap-3">
                <legend className="float-left w-full sm:col-span-2 font-bold mb-1">Travelers</legend>
                {renderField("guestName", "Guest name")}
                {renderField("email", "Guest email", { type: "email" })}
                {renderField("phone", "Phone", { type: "tel" })}
                {renderField("diet", "Allergies and diet", { placeholder: DIET_UNKNOWN })}
                {renderField("companionName", "Traveling with")}
                {draft.companionName.trim() && renderField("companionEmail", "Their email", { type: "email" })}
              </fieldset>

              <fieldset className="bg-white p-4 rounded-xl border border-[#E5DDD0] grid grid-cols-1 sm:grid-cols-2 gap-3">
                <legend className="float-left w-full sm:col-span-2 font-bold mb-1">Retreat and price</legend>
                <label className="block">
                  <span className="flex items-center justify-between text-[11px] font-semibold text-[#5C6B5E] mb-1">
                    <span>Retreat</span>
                    {!draft.retreatSlug && <span className="text-rose-700">Needed</span>}
                  </span>
                  <select
                    value={draft.retreatSlug}
                    onChange={(e) => handleRetreatChange(e.target.value)}
                    className={`w-full px-3 py-2 rounded-lg bg-[#FAF7F2] border ${draft.retreatSlug ? "border-[#E5DDD0]" : "border-rose-300"}`}
                  >
                    <option value="">Choose a retreat</option>
                    {cohorts.map((c) => (
                      <option key={c.slug} value={c.slug}>
                        {c.title} ({c.dates})
                      </option>
                    ))}
                  </select>
                </label>
                {renderField("dates", "Dates")}
                {renderField("roomTier", "Room", { list: "paste-booking-rooms" })}
                {renderField("reservationNumber", "VAX reservation number")}
                {renderField("total", "Package total (USD)", { type: "number" })}
                {renderField("paid", "Already paid (USD)", { type: "number", placeholder: "0" })}
                <datalist id="paste-booking-rooms">
                  {(cohort?.room_tiers || []).map((tier) => (
                    <option key={tier.name} value={tier.name} />
                  ))}
                </datalist>
                {paid > 0 && total >= paid && (
                  <p className="sm:col-span-2 text-[#5C6B5E]">
                    Saving records {usd(paid)} as a payment received. {usd(total - paid)} stays due.
                  </p>
                )}
              </fieldset>

              <fieldset className="bg-white p-4 rounded-xl border border-[#E5DDD0] grid grid-cols-1 sm:grid-cols-2 gap-3">
                <legend className="float-left w-full sm:col-span-2 font-bold mb-1">Flight</legend>
                {renderField("airline", "Airline")}
                {renderField("flightNumber", "Flight number")}
                {renderField("originAirport", "From")}
                {renderField("arrivalAirport", "To")}
              </fieldset>
            </>
          )}
        </div>

        <div className="px-5 py-3.5 bg-white border-t border-[#E5DDD0] flex items-center justify-end gap-2">
          <button
            type="button"
            onClick={handleClose}
            disabled={isSaving}
            className="px-3.5 py-2 text-xs font-medium text-[#5C6B5E] hover:text-[#2D3E35] cursor-pointer"
          >
            Close
          </button>
          <button
            type="button"
            onClick={handleSave}
            disabled={isSaving || !draft}
            className="inline-flex items-center gap-2 px-5 py-2.5 rounded-xl bg-[#2D3E35] hover:bg-[#1F2C25] disabled:opacity-50 text-[#FAF7F2] text-xs font-bold transition-colors cursor-pointer"
          >
            {isSaving ? <Loader2 className="w-4 h-4 animate-spin" /> : <CheckCircle2 className="w-4 h-4 text-emerald-400" />}
            {isSaving ? "Saving..." : "Save booking"}
          </button>
        </div>
      </div>
    </div>
  );
}

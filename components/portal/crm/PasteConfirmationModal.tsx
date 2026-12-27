"use client";

import React, { useEffect, useRef, useState } from "react";
import { AlertCircle, ArrowRight, CheckCircle2, ClipboardPaste, Loader2, X } from "lucide-react";
import {
  CRMCohortItem,
  createCrmTrip,
  fetchCrmCohorts,
} from "@/lib/sidecar-api";
import { DIET_UNKNOWN, usd } from "@/lib/crm-display";
import { ConfirmedBlock, ParsedConfirmation, itineraryFrom, readConfirmation } from "@/lib/confirmation-text";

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
  arrivalTime: string;
  reservationNumber: string;
  confirmationCode: string;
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

/** The one retreat the text names by its town, resort or airport. Two matches are left for a person to settle. */
function retreatNamedIn(text: string, cohorts: CRMCohortItem[]): CRMCohortItem | undefined {
  const lower = text.toLowerCase();
  const named = cohorts.filter((c) => {
    const names = [(c.destination || "").split(",")[0], c.resort_name || ""].map((n) => n.trim().toLowerCase());
    const airport = (c.gateway_airport || "").trim().toUpperCase();
    return names.some((n) => n.length > 3 && lower.includes(n)) || (airport.length === 3 && new RegExp(`\\b${airport}\\b`).test(text));
  });
  return named.length === 1 ? named[0] : undefined;
}

function draftFromText(found: ParsedConfirmation, text: string, cohorts: CRMCohortItem[]): BookingDraft {
  const cohort = retreatNamedIn(text, cohorts);
  const lower = text.toLowerCase();
  const namedRooms = (cohort?.room_tiers || []).filter((tier) => lower.includes(tier.name.toLowerCase()));
  return {
    guestName: found.guestName,
    email: found.email,
    phone: found.phone,
    diet: found.diet,
    companionName: found.companionName,
    companionEmail: "",
    retreatSlug: cohort?.slug || "",
    dates: found.dates || cohort?.dates || "",
    roomTier: found.roomTier || (namedRooms.length === 1 ? namedRooms[0].name : ""),
    total: amountText(found.total),
    paid: amountText(found.paid),
    airline: found.airline,
    flightNumber: found.flightNumber,
    originAirport: found.originAirport,
    arrivalAirport: found.arrivalAirport,
    arrivalTime: found.arrivalTime,
    reservationNumber: found.reservationNumber,
    confirmationCode: found.confirmationCode,
  };
}

/** What the booking form takes over when this window is opened from it. */
export interface ConfirmationDetails extends BookingDraft {
  isLieFlat: boolean;
  blocks: ConfirmedBlock[];
}

interface PasteConfirmationModalProps {
  isOpen: boolean;
  onClose: () => void;
  /** Given when the booking form opened this window: the details go into that form, and nothing is saved here. */
  onUse?: (details: ConfirmationDetails) => void;
}

/**
 * The one place to paste a VAX page, supplier voucher, airline email or guest message. It is mounted once, in the
 * portal layout, and opens on the "kai:vax:open" event.
 */
export default function PasteConfirmationModal({ isOpen, onClose, onUse }: PasteConfirmationModalProps) {
  const [cohorts, setCohorts] = useState<CRMCohortItem[]>([]);
  const [pastedText, setPastedText] = useState("");
  const [draft, setDraft] = useState<BookingDraft | null>(null);
  const [found, setFound] = useState<ParsedConfirmation | null>(null);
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

  const closeRef = useRef(handleClose);
  useEffect(() => {
    closeRef.current = handleClose;
  });

  useEffect(() => {
    if (!isOpen) return;
    const handleKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      // Before the window underneath sees it, so one press closes one window.
      e.stopImmediatePropagation();
      closeRef.current();
    };
    window.addEventListener("keydown", handleKey, true);
    return () => window.removeEventListener("keydown", handleKey, true);
  }, [isOpen]);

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
    const read = readConfirmation(text);
    setFound(read);
    setDraft(draftFromText(read, text, cohorts));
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
    if (booking.companionName.trim() && booking.companionEmail.trim().toLowerCase() === booking.email.trim().toLowerCase()) {
      return "The two travelers need different email addresses.";
    }
    return null;
  };

  const blocks: ConfirmedBlock[] =
    draft && found
      ? itineraryFrom({
          ...found,
          airline: draft.airline.trim(),
          flightNumber: draft.flightNumber.trim(),
          originAirport: draft.originAirport.trim(),
          arrivalAirport: draft.arrivalAirport.trim(),
          arrivalTime: draft.arrivalTime.trim(),
          roomTier: draft.roomTier.trim(),
          confirmationCode: draft.confirmationCode.trim(),
        })
      : [];

  const handleUse = () => {
    if (!draft || !onUse) return;
    onUse({ ...draft, isLieFlat: /lie-flat/i.test(found?.cabin || ""), blocks });
    handleClose();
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
      const reservationNumber = draft.reservationNumber.trim();
      const flight = Object.fromEntries(
        Object.entries({
          airline: draft.airline.trim(),
          flight_number: draft.flightNumber.trim(),
          departure_airport: draft.flightNumber.trim() ? draft.originAirport.trim() : "",
          arrival_airport: draft.flightNumber.trim() ? draft.arrivalAirport.trim() : "",
          arrival_time: draft.flightNumber.trim() ? draft.arrivalTime.trim() : "",
          confirmation_code: draft.confirmationCode.trim(),
        }).filter(([, value]) => value)
      );
      const retreatTitle = cohort?.title || draft.retreatSlug;
      // One request, so the guest, their companion and the booking are saved together or not at all.
      const { trip } = await createCrmTrip({
        client_name: draft.guestName.trim(),
        client_email: draft.email.trim().toLowerCase(),
        client_phone: draft.phone.trim() || undefined,
        client_diet: draft.diet.trim() || undefined,
        companion_name: draft.companionName.trim() || undefined,
        companion_email: draft.companionName.trim() ? draft.companionEmail.trim().toLowerCase() : undefined,
        reservation_number: reservationNumber || undefined,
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
        itinerary_blocks: blocks,
      });

      const message = `Saved ${trip.client_name}'s booking for ${retreatTitle}: ${usd(total)} total, ${usd(paid)} paid.`;
      setSavedMessage(message);
      setDraft(null);
      setPastedText("");
      window.dispatchEvent(new Event("crm-updated"));
      window.dispatchEvent(new Event("intakes-updated"));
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
      className="fixed inset-0 z-[60] flex items-center justify-center p-3 sm:p-4 bg-black/55 backdrop-blur-xs animate-in fade-in"
    >
      <div className="bg-[#FAF7F2] text-[#2D3E35] w-full max-w-3xl rounded-2xl border border-[#E5DDD0] shadow-2xl overflow-hidden flex flex-col max-h-[92vh]">
        <div className="px-5 py-4 bg-white border-b border-[#E5DDD0] flex items-start justify-between gap-3">
          <div>
            <h2 id="paste-booking-title" className="font-serif text-lg font-bold">
              Paste a confirmation
            </h2>
            <p className="text-xs text-[#5C6B5E]">
              {onUse
                ? "Paste a voucher or airline email. What it says goes into the booking form; nothing is saved yet."
                : "Paste a VAX page, supplier voucher, airline email or guest message. Check every field before saving."}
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
                {draft ? "Read again" : "Read text"}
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
                {renderField("confirmationCode", "Airline or hotel booking code")}
                {renderField("total", "Package total (USD)", { type: "number" })}
                {renderField("paid", "Already paid (USD)", { type: "number", placeholder: "0" })}
                <datalist id="paste-booking-rooms">
                  {(cohort?.room_tiers || []).map((tier) => (
                    <option key={tier.name} value={tier.name} />
                  ))}
                </datalist>
                {onUse && paid > 0 && (
                  <p className="sm:col-span-2 text-amber-900">
                    The {usd(paid)} already paid is not carried into the form. Record it from Billing once the booking is saved.
                  </p>
                )}
                {!onUse && paid > 0 && total >= paid && (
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
                {renderField("arrivalTime", "Arrival time")}
              </fieldset>

              {blocks.length > 0 && (
                <div className="bg-white p-4 rounded-xl border border-[#E5DDD0] space-y-1.5">
                  <p className="font-bold">Goes into the itinerary</p>
                  {blocks.map((block) => (
                    <p key={block.title}>
                      <span className="font-semibold">
                        Day {block.day}
                        {block.time ? `, ${block.time}` : ""}: {block.title}.
                      </span>{" "}
                      <span className="text-[#5C6B5E]">{block.description}</span>
                    </p>
                  ))}
                </div>
              )}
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
            onClick={onUse ? handleUse : handleSave}
            disabled={isSaving || !draft}
            className="inline-flex items-center gap-2 px-5 py-2.5 rounded-xl bg-[#2D3E35] hover:bg-[#1F2C25] disabled:opacity-50 text-[#FAF7F2] text-xs font-bold transition-colors cursor-pointer"
          >
            {isSaving ? <Loader2 className="w-4 h-4 animate-spin" /> : <CheckCircle2 className="w-4 h-4 text-emerald-400" />}
            {onUse ? "Use in this booking" : isSaving ? "Saving..." : "Save booking"}
          </button>
        </div>
      </div>
    </div>
  );
}

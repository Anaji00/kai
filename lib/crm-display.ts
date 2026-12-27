/**
 * How the CRM words what it knows about a guest. A missing fact is shown as missing: these strings
 * reach kitchens, drivers and resorts, where a comfortable default reads as a confirmed one.
 */
import type { CRMTripItem, PassportStatus } from "@/lib/sidecar-api";

const OFFICE_TIMEZONE = "America/Chicago";

/** Commission staff expect on a booking before the supplier confirms the real figure. */
export const EXPECTED_COMMISSION_PCT = 14.5;
export const ADVISOR_SPLIT_PCT = 90;

export const DIET_UNKNOWN = "Not provided: ask guest";

const CANCELLED = new Set(["CANCELLED", "CANCELLED_WITH_REFUND", "CANCELLED_FORFEITED"]);
const WAITLISTED = new Set(["WAITLIST", "WAITLIST_PRIORITY"]);
const QUOTES = new Set(["INQUIRY", "PROPOSED_ITINERARY", "PROPOSAL_SIGNED"]);

const TRIP_STATUS_LABELS: Record<string, string> = {
  INQUIRY: "Inquiry",
  PROPOSED_ITINERARY: "Proposed",
  PROPOSAL_SIGNED: "Proposal signed",
  DEPOSIT_PAID: "Deposit paid",
  CONFIRMED: "Confirmed",
  WAITLIST: "Waitlist",
  WAITLIST_PRIORITY: "Waitlist",
  IN_PROGRESS: "In retreat",
  IN_RETREAT: "In retreat",
  COMPLETED: "Completed",
  CANCELLED: "Cancelled",
  CANCELLED_WITH_REFUND: "Cancelled, refunded",
  CANCELLED_FORFEITED: "Cancelled, forfeited",
  MEDICAL_FREEZE: "Medical freeze",
  FORCE_MAJEURE_POSTPONED: "Postponed",
};

function humanize(code: string): string {
  const words = code.replace(/_/g, " ").trim().toLowerCase();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

const upper = (value?: string | null) => (value || "").trim().toUpperCase();

export function tripStatusLabel(status?: string | null): string {
  const code = upper(status);
  return TRIP_STATUS_LABELS[code] || (code ? humanize(code) : "No status");
}

export const isCancelledTrip = (status?: string | null) => CANCELLED.has(upper(status));
export const isWaitlistedTrip = (status?: string | null) => WAITLISTED.has(upper(status));
export const isQuotedTrip = (status?: string | null) => QUOTES.has(upper(status));

/** The guest has a place on this retreat: not cancelled, on hold, moved, waiting, or finished. */
export function holdsPlace(status?: string | null): boolean {
  const code = upper(status);
  return (
    !CANCELLED.has(code) &&
    !WAITLISTED.has(code) &&
    !["MEDICAL_FREEZE", "FORCE_MAJEURE_POSTPONED", "COMPLETED"].includes(code)
  );
}

export function sameSlug(a?: string | null, b?: string | null): boolean {
  const slug = (a || "").trim().toLowerCase();
  return slug !== "" && slug === (b || "").trim().toLowerCase();
}

export function medicalStatusLabel(status?: string | null): string {
  const code = upper(status);
  if (!code || code === "PENDING_REVIEW") return "Needs review";
  return humanize(code);
}

export function waiverStatusLabel(status?: string | null): string {
  return humanize(upper(status) || "PENDING");
}

const PASSPORT_LABELS: Record<PassportStatus, string> = {
  MISSING: "Expiry date missing",
  REJECTED: "Needs a new document",
  EXPIRED: "Expired",
  TOO_SHORT: "Too short for this trip",
  EXPIRING: "Valid, renew soon",
  VALID: "Valid",
};

export function passportLabel(status?: PassportStatus | null): string {
  return status ? PASSPORT_LABELS[status] : PASSPORT_LABELS.MISSING;
}

export const passportNeedsAction = (status?: PassportStatus | null) => status !== "VALID" && status !== "EXPIRING";

/** The email a guest can really be reached at, or an empty string for the CRM's own stand-ins. */
export function realEmail(email?: string | null): string {
  const clean = (email || "").trim();
  return !clean || /@(kai-guest\.com|example\.(com|org|net))$/i.test(clean) ? "" : clean;
}

/** WhatsApp link, or null without a usable number. A bare 10-digit number is read as a US one. */
export function whatsAppLink(phone: string | null | undefined, message: string): string | null {
  const digits = (phone || "").replace(/\D/g, "");
  if (digits.length < 10) return null;
  const number = digits.length === 10 ? `1${digits}` : digits;
  return `https://wa.me/${number}?text=${encodeURIComponent(message)}`;
}

/** The booked flight, or an empty string when none is on file. */
export function flightLabel(trip: Pick<CRMTripItem, "smart_flight" | "flight_details">): string {
  const flight = trip.smart_flight || {};
  const booked = [flight.airline, flight.flight_number].filter(Boolean).join(" ").trim();
  if (booked) return booked;
  const details = (trip.flight_details || "").trim();
  return /awaiting/i.test(details) ? "" : details;
}

/** Diet and health notes together: an allergy is often written in only one of the two. */
export function careNotes(diet?: string | null, health?: string | null): string {
  return [diet, health].map((note) => (note || "").trim()).filter(Boolean).join(" | ");
}

/** Today's date in the office, as YYYY-MM-DD. The UTC date is already tomorrow on a Houston evening. */
export function officeToday(): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: OFFICE_TIMEZONE }).format(new Date());
}

export function addDays(isoDay: string, days: number): string {
  const date = new Date(`${isoDay}T00:00:00Z`);
  date.setUTCDate(date.getUTCDate() + days);
  return date.toISOString().slice(0, 10);
}

const DAY_FORMAT: Intl.DateTimeFormatOptions = { month: "short", day: "numeric", year: "numeric" };

/** A recorded moment, or null for a plain calendar date. A date stored as a timestamp reads exactly midnight. */
function toMoment(iso?: string | null): Date | null {
  const match = (iso || "").match(/^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)\s*(Z|[+-]\d{2}:?\d{2})?$/i);
  if (!match || /^00:00(:00(\.0+)?)?$/.test(match[2])) return null;
  // The server records UTC, and some rows leave the zone out.
  const moment = new Date(`${match[1]}T${match[2]}${match[3] || "Z"}`);
  return Number.isNaN(moment.getTime()) ? null : moment;
}

/** Formats a day. A calendar date is never shifted; a recorded moment shows the day it was in the office. */
export function formatDay(iso?: string | null): string {
  const moment = toMoment(iso);
  if (moment) return moment.toLocaleDateString("en-US", { ...DAY_FORMAT, timeZone: OFFICE_TIMEZONE });
  const match = (iso || "").match(/^\d{4}-\d{2}-\d{2}/);
  if (!match) return iso || "";
  return new Date(`${match[0]}T00:00:00Z`).toLocaleDateString("en-US", { ...DAY_FORMAT, timeZone: "UTC" });
}

/** When something happened, in office time, such as "Dec 26, 2026, 9:07 PM". */
export function formatMoment(iso?: string | null): string {
  const moment = toMoment(iso);
  if (!moment) return formatDay(iso);
  return moment.toLocaleString("en-US", { ...DAY_FORMAT, hour: "numeric", minute: "2-digit", timeZone: OFFICE_TIMEZONE });
}

export function daysBetween(fromIsoDay: string, toIsoDay: string): number {
  return Math.round((Date.parse(`${toIsoDay}T00:00:00Z`) - Date.parse(`${fromIsoDay}T00:00:00Z`)) / 86_400_000);
}

export function relativeDays(days: number): string {
  if (days === 0) return "today";
  if (days === 1) return "tomorrow";
  if (days === -1) return "yesterday";
  return days > 0 ? `in ${days} days` : `${-days} days ago`;
}

export const usd = (amount?: number | null) =>
  `$${Number(amount || 0).toLocaleString("en-US", { maximumFractionDigits: 2 })}`;

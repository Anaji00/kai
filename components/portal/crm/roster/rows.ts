import type { CRMClientItem, CRMCohortItem, CRMTripItem } from "@/lib/sidecar-api";
import { RETREATS } from "@/lib/retreats";
import { flightLabel, isCancelledTrip, isWaitlistedTrip, medicalStatusLabel, realEmail, sameSlug } from "@/lib/crm-display";

export type BookingStatus =
  | "Inquiry"
  | "Proposed"
  | "Deposit Paid"
  | "Confirmed"
  | "In Retreat"
  | "Waitlist"
  | "Completed"
  | "Postponed"
  | "Cancelled"
  | "Medical Freeze";

/** One line of the guest table: a booking, with what is known about its guest. */
export interface AttendeeRow {
  /** The booking's id. */
  id: string;
  clientId?: string;
  crmTripId?: string;
  name: string;
  email: string;
  phone: string;
  sanctuarySlug: string;
  sanctuaryName: string;
  checkInDate: string;
  roomTier: string;
  roomNumber: string;
  bookingStatus: BookingStatus;
  totalPrice: number;
  amountPaid: number;
  balanceDue: number;
  /** Empty when no flight is on file. */
  flightDetails: string;
  dietaryNotes: string;
  healthNotes: string;
  /** Only the allergy sentences of the health notes. Lists for hotels and kitchens use this, never healthNotes. */
  allergyNotes: string;
  clinicalFlags?: string[];
  waiverStatus?: "Pending" | "Signed" | "Exempt";
  medicalClearance: string;
  companionName?: string;
  readinessScore?: number;
  /** What the server still counts as missing for this guest, such as "Liability Waiver". */
  missingItems?: string[];
}

export type RosterLens = "ALL" | "ALERTS" | "BALANCE_DUE" | "MISSING_FLIGHT" | "PENDING_CLEARANCE";
export type SortField = "name" | "sanctuaryName" | "roomTier" | "bookingStatus" | "totalPrice" | "amountPaid" | "balanceDue";

export interface RetreatOption {
  slug: string;
  name: string;
}

export interface RosterFilters {
  search: string;
  retreat: string;
  status: string;
  lens: RosterLens;
}

export const NO_FILTERS: RosterFilters = { search: "", retreat: "ALL", status: "ALL", lens: "ALL" };

const WEBSITE_RETREATS: RetreatOption[] = RETREATS.map((r) => ({
  slug: r.id === "riviera-2026" ? "riviera-maya" : r.id,
  name: `${r.destination} (${r.dates})`,
}));

export const ROOM_TIER_OPTIONS = [
  "Private Villa Sanctuary",
  "Oceanfront King Suite",
  "Private Cliffside Plunge Villa",
  "Two-Bedroom Oceanfront Penthouse Villa",
  "Shared Ocean Pavilion",
  "Oceanfront Villa Suite",
  "Master Sanctuary Villa",
  "Garden Canopy Suite",
];

export const STATUS_CONFIG: Record<BookingStatus, { dbStatus: string; bg: string; option: string }> = {
  Inquiry: { dbStatus: "INQUIRY", bg: "bg-sky-600 hover:bg-sky-700", option: "text-sky-800" },
  Proposed: { dbStatus: "PROPOSED_ITINERARY", bg: "bg-sky-700 hover:bg-sky-800", option: "text-sky-900" },
  "Deposit Paid": { dbStatus: "DEPOSIT_PAID", bg: "bg-amber-600 hover:bg-amber-700", option: "text-amber-800" },
  Confirmed: { dbStatus: "CONFIRMED", bg: "bg-emerald-600 hover:bg-emerald-700", option: "text-emerald-800" },
  "In Retreat": { dbStatus: "IN_PROGRESS", bg: "bg-teal-700 hover:bg-teal-800", option: "text-teal-800" },
  Waitlist: { dbStatus: "WAITLIST", bg: "bg-purple-600 hover:bg-purple-700", option: "text-purple-800" },
  Completed: { dbStatus: "COMPLETED", bg: "bg-stone-500 hover:bg-stone-600", option: "text-stone-800" },
  Postponed: { dbStatus: "FORCE_MAJEURE_POSTPONED", bg: "bg-stone-600 hover:bg-stone-700", option: "text-stone-800" },
  Cancelled: { dbStatus: "CANCELLED", bg: "bg-rose-700 hover:bg-rose-800", option: "text-rose-800" },
  "Medical Freeze": { dbStatus: "MEDICAL_FREEZE", bg: "bg-indigo-700 hover:bg-indigo-800", option: "text-indigo-800" },
};
export const BOOKING_STATUSES = Object.keys(STATUS_CONFIG) as BookingStatus[];

function toBookingStatus(raw: string | undefined): BookingStatus {
  const status = (raw || "").trim().toUpperCase();
  if (isCancelledTrip(status)) return "Cancelled";
  if (isWaitlistedTrip(status)) return "Waitlist";
  if (status === "PROPOSAL_SIGNED") return "Proposed";
  if (status === "IN_RETREAT") return "In Retreat";
  // An unknown status must never read as a confirmed booking.
  return BOOKING_STATUSES.find((name) => STATUS_CONFIG[name].dbStatus === status) || "Inquiry";
}

const INACTIVE = new Set<BookingStatus>(["Cancelled", "Medical Freeze", "Postponed"]);
export const isInactiveRow = (r: AttendeeRow) => INACTIVE.has(r.bookingStatus);

/** The guest has agreed to travel, so money, flights and paperwork are due from them. */
export const isBookedRow = (r: AttendeeRow) =>
  r.bookingStatus === "Deposit Paid" || r.bookingStatus === "Confirmed" || r.bookingStatus === "In Retreat";

export const owesBalance = (r: AttendeeRow) => isBookedRow(r) && r.balanceDue > 0;
export const lacksFlight = (r: AttendeeRow) => isBookedRow(r) && !r.flightDetails;
export const lacksWaiver = (r: AttendeeRow) => isBookedRow(r) && r.waiverStatus === "Pending";
export const lacksClearance = (r: AttendeeRow) => lacksWaiver(r) || (isBookedRow(r) && r.medicalClearance !== "Cleared");

export function hasDietAlert(r: AttendeeRow): boolean {
  if (isInactiveRow(r)) return false;
  if ((r.clinicalFlags || []).some((flag) => !flag.startsWith("MEDICAL_"))) return true;
  const diet = r.dietaryNotes.trim();
  return diet !== "" && !/^(none|no restrictions?|standard|no known allergies)\b/i.test(diet);
}

/** A booked guest who still owes us money, a document or an answer: any of the server's six readiness checks. */
export const needsChasing = (r: AttendeeRow) => isBookedRow(r) && (r.missingItems || []).length > 0;

const GUEST_WORDS: Record<string, string> = {
  "Deposit Payment": "deposit",
  "Flight Itinerary": "flight details",
  "Liability Waiver": "signed waiver",
  "Medical Clearance": "health form",
  "Passport Expiry Date": "passport expiry date",
  "Passport 6-Mo Validity": "renewed passport (valid for six months after the retreat)",
  "Dietary Profile": "dietary needs",
};

/** What to ask the guest for, in words a guest understands. */
export const missingForGuest = (r: AttendeeRow): string[] =>
  (r.missingItems || []).map((item) => GUEST_WORDS[item] || item.replace(/^Final Balance/, "final balance"));

export function retreatOptions(cohorts: CRMCohortItem[], trips: CRMTripItem[]): RetreatOption[] {
  const map = new Map<string, RetreatOption>();
  // The website's own list only stands in until the retreats load from the database.
  if (cohorts.length === 0) WEBSITE_RETREATS.forEach((s) => map.set(s.slug, s));
  for (const c of cohorts) {
    map.set(c.slug, {
      slug: c.slug,
      name: `${c.destination || c.title} (${c.dates})`,
    });
  }
  for (const t of trips) {
    const slug = t.sanctuary_slug;
    if (slug && !map.has(slug)) {
      map.set(slug, {
        slug,
        name: slug.replace(/-/g, " ").replace(/\b\w/g, (ch) => ch.toUpperCase()),
      });
    }
  }
  return Array.from(map.values());
}

export function toAttendeeRows(clients: CRMClientItem[], trips: CRMTripItem[], retreats: RetreatOption[]): AttendeeRow[] {
  const clientById = new Map(clients.map((c) => [c.id, c]));
  const clientByEmail = new Map(clients.map((c) => [c.email.toLowerCase().trim(), c]));

  return trips.map((trip) => {
    // Never matched by name: two guests can share one, and their diets would be swapped.
    const guest =
      (trip.client_id && clientById.get(trip.client_id)) ||
      clientByEmail.get((trip.client_email || "").toLowerCase().trim());
    const bookingStatus = toBookingStatus(trip.status);
    const total = Number(trip.total_investment ?? 0);
    const paid = Number(trip.paid_amount ?? 0);
    const inactive = INACTIVE.has(bookingStatus);
    const waiver = guest?.waiver_status;

    return {
      id: trip.id,
      clientId: guest?.id || trip.client_id,
      crmTripId: trip.crm_trip_id,
      name: trip.client_name || guest?.full_name || "Name missing",
      email: realEmail(trip.client_email || guest?.email),
      phone: trip.client_phone || guest?.phone || "",
      sanctuarySlug: trip.sanctuary_slug,
      sanctuaryName: retreats.find((s) => sameSlug(s.slug, trip.sanctuary_slug))?.name || trip.title,
      checkInDate: trip.dates || "TBD",
      roomTier: trip.room_tier || "",
      roomNumber: trip.assigned_room_number || "",
      bookingStatus,
      totalPrice: total,
      amountPaid: paid,
      balanceDue: inactive ? 0 : Math.max(0, Math.round((total - paid) * 100) / 100),
      flightDetails: flightLabel(trip),
      dietaryNotes: guest?.dietary_requirements || trip.dietary_notes || "",
      healthNotes: guest?.health_notes || "",
      allergyNotes: trip.allergy_notes || "",
      clinicalFlags: trip.clinical_flags || [],
      waiverStatus: waiver === "SIGNED" ? "Signed" : waiver === "EXEMPT" ? "Exempt" : "Pending",
      medicalClearance: medicalStatusLabel(guest?.medical_clearance_status),
      companionName: guest?.companion_name || undefined,
      readinessScore: trip.readiness_score ?? 0,
      missingItems: trip.missing_items || [],
    };
  });
}

const LENS_CHECKS: Record<RosterLens, (r: AttendeeRow) => boolean> = {
  ALL: () => true,
  ALERTS: hasDietAlert,
  BALANCE_DUE: owesBalance,
  MISSING_FLIGHT: lacksFlight,
  PENDING_CLEARANCE: lacksClearance,
};

export const countInLens = (rows: AttendeeRow[], lens: RosterLens) => rows.filter(LENS_CHECKS[lens]).length;

export function filterRows(rows: AttendeeRow[], { search, retreat, status, lens }: RosterFilters): AttendeeRow[] {
  const q = search.trim().toLowerCase();
  return rows.filter(
    (r) =>
      (retreat === "ALL" || sameSlug(r.sanctuarySlug, retreat)) &&
      (status === "ALL" || r.bookingStatus === status) &&
      LENS_CHECKS[lens](r) &&
      (!q ||
        [
          r.name,
          r.email,
          r.phone,
          r.sanctuaryName,
          r.roomTier,
          r.roomNumber,
          r.dietaryNotes,
          r.healthNotes,
          r.flightDetails,
          r.bookingStatus,
        ].some((value) => value.toLowerCase().includes(q)))
  );
}

export function sortRows(rows: AttendeeRow[], field: SortField, order: "asc" | "desc"): AttendeeRow[] {
  const direction = order === "asc" ? 1 : -1;
  return [...rows].sort((a, b) => {
    const [x, y] = [a[field], b[field]];
    return direction * (typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y)));
  });
}

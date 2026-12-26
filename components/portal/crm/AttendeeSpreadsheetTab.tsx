"use client";

import React, { useState, useEffect, useMemo, useRef, useDeferredValue } from "react";
import {
  Plus,
  Download,
  Search,
  CheckCircle2,
  AlertCircle,
  Trash2,
  Printer,
  Copy,
  RefreshCw,
  UserPlus,
  Utensils,
  Plane,
  Sparkles,
  X,
  ArrowUpDown,
  ArrowUp,
  ArrowDown,
  RotateCcw,
  FileText,
} from "lucide-react";
import {
  CRMClientItem,
  CRMTripItem,
  CRMCohortItem,
  executeCopilotCrmAction,
  automateCrmTripOutreach,
  createCrmTrip,
  updateCrmClient,
  updateCrmTripItinerary,
  stageCohortChaserBatch,
  executeBulkTripAction,
  recordCrmTripSplitPayment,
} from "@/lib/sidecar-api";
import { printCohortManifest, printGuestClinicalDossier, printResortRoomingList } from "@/lib/print-export";
import { RETREATS } from "@/lib/retreats";
import {
  DIET_UNKNOWN,
  careNotes,
  flightLabel,
  isCancelledTrip,
  isWaitlistedTrip,
  medicalStatusLabel,
  officeToday,
  realEmail,
  sameSlug,
  usd,
  whatsAppLink,
} from "@/lib/crm-display";

type BookingStatus =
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

export interface AttendeeRow {
  id: string;
  clientId?: string;
  tripId?: string;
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
  notes?: string;
  readinessScore?: number;
  missingItems?: string[];
}

interface AttendeeSpreadsheetTabProps {
  clients: CRMClientItem[];
  trips: CRMTripItem[];
  cohorts?: CRMCohortItem[];
  onRefreshData?: () => void;
  initialLens?: "ALL" | "ALERTS" | "BALANCE_DUE" | "MISSING_FLIGHT" | "PENDING_CLEARANCE";
  externalSanctuaryFilter?: string;
  initialSearch?: string;
  onInspectGuest?: (clientId: string) => void;
  onInspectTrip?: (tripId: string) => void;
}

const DEFAULT_SANCTUARY_OPTIONS = [
  ...RETREATS.map((r) => ({
    slug: r.id === "riviera-2026" ? "riviera-maya" : r.id,
    name: `${r.destination} (${r.dates})`,
    flag: r.country === "Mexico" ? "MX" : r.country.slice(0, 2).toUpperCase(),
  })),
];

const SANCTUARY_OPTIONS = DEFAULT_SANCTUARY_OPTIONS.length
  ? DEFAULT_SANCTUARY_OPTIONS
  : [
    { slug: "puerto-vallarta-2027", name: "Puerto Vallarta, Mexico (Fall 2027)", flag: "MX" },
    { slug: "riviera-maya", name: "Riviera Maya, Mexico (Completed)", flag: "MX" },
  ];

const ROOM_TIER_OPTIONS = [
  "Private Villa Sanctuary",
  "Oceanfront King Suite",
  "Private Cliffside Plunge Villa",
  "Two-Bedroom Oceanfront Penthouse Villa",
  "Shared Ocean Pavilion",
  "Oceanfront Villa Suite",
  "Master Sanctuary Villa",
  "Garden Canopy Suite",
];

const STATUS_CONFIG: Record<BookingStatus, { dbStatus: string; bg: string; option: string }> = {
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
const BOOKING_STATUSES = Object.keys(STATUS_CONFIG) as BookingStatus[];

function toBookingStatus(raw: string | undefined): BookingStatus {
  const status = (raw || "").trim().toUpperCase();
  if (isCancelledTrip(status)) return "Cancelled";
  if (isWaitlistedTrip(status)) return "Waitlist";
  if (status === "PROPOSAL_SIGNED") return "Proposed";
  if (status === "IN_RETREAT") return "In Retreat";
  // An unknown status must never read as a confirmed booking.
  return BOOKING_STATUSES.find((name) => STATUS_CONFIG[name].dbStatus === status) || "Inquiry";
}

const isInactiveRow = (r: AttendeeRow) =>
  r.bookingStatus === "Cancelled" || r.bookingStatus === "Medical Freeze" || r.bookingStatus === "Postponed";

/** The guest has agreed to travel, so money, flights and paperwork are due from them. */
const isBookedRow = (r: AttendeeRow) =>
  r.bookingStatus === "Deposit Paid" || r.bookingStatus === "Confirmed" || r.bookingStatus === "In Retreat";

const owesBalance = (r: AttendeeRow) => isBookedRow(r) && r.balanceDue > 0;
const lacksFlight = (r: AttendeeRow) => isBookedRow(r) && !r.flightDetails;
const lacksWaiver = (r: AttendeeRow) => isBookedRow(r) && r.waiverStatus === "Pending";
const lacksClearance = (r: AttendeeRow) => lacksWaiver(r) || (isBookedRow(r) && r.medicalClearance !== "Cleared");

function hasDietAlert(r: AttendeeRow): boolean {
  if (isInactiveRow(r)) return false;
  if ((r.clinicalFlags || []).some((flag) => !flag.startsWith("MEDICAL_"))) return true;
  const diet = r.dietaryNotes.trim();
  return diet !== "" && !/^(none|no restrictions?|standard|no known allergies)\b/i.test(diet);
}

/** A cell that saves when you leave it or press Enter, not on every key. Escape restores the saved value. */
function EditableCell({
  value,
  onCommit,
  label,
  type = "text",
  placeholder,
  className,
}: {
  value: string;
  onCommit: (value: string) => void;
  label: string;
  type?: "text" | "number";
  placeholder?: string;
  className: string;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  return (
    <input
      type={type}
      aria-label={label}
      placeholder={placeholder}
      value={draft ?? value}
      onFocus={() => setDraft(value)}
      onChange={(e) => setDraft(e.target.value)}
      onBlur={() => {
        if (draft !== null && draft.trim() !== value.trim()) onCommit(draft.trim());
        setDraft(null);
      }}
      onKeyDown={(e) => {
        if (e.key === "Enter") e.currentTarget.blur();
        if (e.key === "Escape") {
          e.stopPropagation();
          setDraft(value);
        }
      }}
      className={className}
    />
  );
}

function escapeCsvCell(raw: unknown): string {
  const str = String(raw ?? "").replace(/\r?\n/g, " ").trim();
  // Prevent spreadsheet formula injection (=, +, -, @) while keeping negative numbers safe
  const safeStr = /^[=+\-@]/.test(str) && !/^-\d+(\.\d+)?$/.test(str) ? `'${str}` : str;
  return `"${safeStr.replace(/"/g, '""')}"`;
}

function downloadCsvRows(filename: string, headers: string[], rowsData: unknown[][]) {
  const csvContent = [
    headers.map(escapeCsvCell).join(","),
    ...rowsData.map((row) => row.map(escapeCsvCell).join(",")),
  ].join("\n");
  const blob = new Blob(["\uFEFF" + csvContent], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.setAttribute("href", url);
  link.setAttribute("download", filename);
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  URL.revokeObjectURL(url);
}

export default function AttendeeSpreadsheetTab({
  clients,
  trips,
  cohorts = [],
  onRefreshData,
  initialLens,
  externalSanctuaryFilter,
  initialSearch,
  onInspectGuest,
  onInspectTrip,
}: AttendeeSpreadsheetTabProps) {
  const sanctuaryOptions = useMemo(() => {
    const map = new Map<string, { slug: string; name: string; flag: string }>();
    // The website's own list only stands in until the retreats load from the database.
    if (cohorts.length === 0) SANCTUARY_OPTIONS.forEach((s) => map.set(s.slug, s));
    for (const c of cohorts) {
      map.set(c.slug, {
        slug: c.slug,
        name: `${c.destination || c.title} (${c.dates})`,
        flag: (c.country || "MX").slice(0, 2).toUpperCase(),
      });
    }
    for (const t of trips) {
      const slug = t.sanctuary_slug;
      if (slug && !map.has(slug)) {
        map.set(slug, {
          slug,
          name: slug.replace(/-/g, " ").replace(/\b\w/g, (ch) => ch.toUpperCase()),
          flag: "?",
        });
      }
    }
    return Array.from(map.values());
  }, [cohorts, trips]);

  const [rows, setRows] = useState<AttendeeRow[]>([]);
  const [searchQuery, setSearchQuery] = useState("");
  const deferredSearchQuery = useDeferredValue(searchQuery);
  const [destinationFilter, setDestinationFilter] = useState("ALL");
  const [statusFilter, setStatusFilter] = useState("ALL");
  const [saveState, setSaveState] = useState<"idle" | "saving" | "saved" | "error">("idle");
  const [saveMessage, setSaveMessage] = useState<string>("");

  // Interactive Column Sorting State
  const [sortField, setSortField] = useState<
    "name" | "sanctuaryName" | "roomTier" | "bookingStatus" | "totalPrice" | "amountPaid" | "balanceDue"
  >("name");
  const [sortOrder, setSortOrder] = useState<"asc" | "desc">("asc");

  // 1-Line Quick Add Bar State
  const [showQuickAdd, setShowQuickAdd] = useState(false);
  const [quickName, setQuickName] = useState("");
  const [quickEmail, setQuickEmail] = useState("");
  const [quickSanctuary, setQuickSanctuary] = useState("");
  const [quickRoom, setQuickRoom] = useState("Oceanfront King Suite");
  const [quickTotal, setQuickTotal] = useState("");
  const [quickPaid, setQuickPaid] = useState("");
  const [addingGuest, setAddingGuest] = useState(false);

  // Milestone Chaser & Bulk Broadcast State
  const [chaserMilestone, setChaserMilestone] = useState<"T-60" | "T-30" | "T-14" | "T-7">("T-30");
  const [stagingChaserBatch, setStagingChaserBatch] = useState(false);
  const [bulkHost, setBulkHost] = useState("Kareena Islam");
  const [showBulkBroadcast, setShowBulkBroadcast] = useState(false);
  const [bulkBroadcastMsg, setBulkBroadcastMsg] = useState("");
  const [bulkBusy, setBulkBusy] = useState(false);

  // 1-Click GUI Hospitality Quick Tools State
  const [showAutoChasePanel, setShowAutoChasePanel] = useState(false);
  const [showExportMenu, setShowExportMenu] = useState(false);
  // Concierge Lens Triage Filter State
  const [activeLens, setActiveLens] = useState<"ALL" | "ALERTS" | "BALANCE_DUE" | "MISSING_FLIGHT" | "PENDING_CLEARANCE">(
    initialLens || "ALL"
  );

  // 0-Hop Inline Quick Payment Popover State
  const [quickPayRow, setQuickPayRow] = useState<AttendeeRow | null>(null);
  const [quickPayAmount, setQuickPayAmount] = useState<string>("");
  const [quickPayMethod, setQuickPayMethod] = useState<string>("Card / VAX Payment");
  const [quickPayRef, setQuickPayRef] = useState<string>("");
  const [quickPayBusy, setQuickPayBusy] = useState<boolean>(false);

  const openQuickPay = (row: AttendeeRow) => {
    setQuickPayRow(row);
    setQuickPayAmount(String(Math.max(0, row.balanceDue)));
    setQuickPayMethod("Card / VAX Payment");
    setQuickPayRef("");
  };

  const handleSubmitQuickPay = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!quickPayRow?.tripId) return;
    const amt = parseFloat(quickPayAmount);
    if (!Number.isFinite(amt) || amt <= 0) return;
    setQuickPayBusy(true);
    setSaveState("saving");
    try {
      await recordCrmTripSplitPayment(
        quickPayRow.tripId,
        amt,
        quickPayMethod,
        quickPayRef.trim() || "No reference given",
        "Logged inline from Guest Roster",
        "USD",
        1.0,
        amt
      );
      setSaveState("saved");
      setSaveMessage(`Logged $${amt.toLocaleString()} payment for ${quickPayRow.name}`);
      setQuickPayRow(null);
      onRefreshData?.();
    } catch (err) {
      setSaveState("error");
      setSaveMessage(err instanceof Error ? err.message : "Could not record payment.");
    } finally {
      setQuickPayBusy(false);
    }
  };

  useEffect(() => {
    if (initialLens) {
      setActiveLens(initialLens);
    }
  }, [initialLens]);

  useEffect(() => {
    if (externalSanctuaryFilter !== undefined) {
      setDestinationFilter(externalSanctuaryFilter);
    }
  }, [externalSanctuaryFilter]);

  useEffect(() => {
    if (initialSearch) {
      setSearchQuery(initialSearch);
    }
  }, [initialSearch]);

  const handleSort = (
    field: "name" | "sanctuaryName" | "roomTier" | "bookingStatus" | "totalPrice" | "amountPaid" | "balanceDue"
  ) => {
    if (sortField === field) {
      setSortOrder((prev) => (prev === "asc" ? "desc" : "asc"));
    } else {
      setSortField(field);
      setSortOrder("asc");
    }
  };

  const handleResetAllFilters = () => {
    setSearchQuery("");
    setDestinationFilter("ALL");
    setStatusFilter("ALL");
    setActiveLens("ALL");
  };

  const renderSortIcon = (
    field: "name" | "sanctuaryName" | "roomTier" | "bookingStatus" | "totalPrice" | "amountPaid" | "balanceDue"
  ) => {
    if (sortField !== field) {
      return <ArrowUpDown className="w-3 h-3 text-[#5C6B5E]/50 ml-1 inline shrink-0" />;
    }
    return sortOrder === "asc" ? (
      <ArrowUp className="w-3 h-3 text-[#2D3E35] ml-1 inline shrink-0" />
    ) : (
      <ArrowDown className="w-3 h-3 text-[#2D3E35] ml-1 inline shrink-0" />
    );
  };

  // Multi-Select Batch Actions State
  const [selectedRowIds, setSelectedRowIds] = useState<Set<string>>(new Set());
  const searchInputRef = useRef<HTMLInputElement>(null);

  // Keyboard shortcut listener (/ to focus search, Escape to blur/clear)
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (
        e.key === "/" &&
        document.activeElement?.tagName !== "INPUT" &&
        document.activeElement?.tagName !== "TEXTAREA"
      ) {
        e.preventDefault();
        searchInputRef.current?.focus();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, []);

  const dietAlertCount = useMemo(() => rows.filter(hasDietAlert).length, [rows]);
  const balanceDueCount = useMemo(() => rows.filter(owesBalance).length, [rows]);
  const missingFlightCount = useMemo(() => rows.filter(lacksFlight).length, [rows]);
  const pendingClearanceCount = useMemo(() => rows.filter(lacksClearance).length, [rows]);
  const needsChaseRows = useMemo(
    () => rows.filter((r) => owesBalance(r) || lacksFlight(r) || lacksWaiver(r)),
    [rows]
  );

  const handleToggleSelectRow = (id: string) => {
    setSelectedRowIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const selectedRows = rows.filter((r) => selectedRowIds.has(r.id));
  const selectedTripIds = selectedRows.flatMap((r) => (r.tripId ? [r.tripId] : []));

  /** Runs one change against the CRM and reports what really happened. */
  const runSave = async (action: () => Promise<string>): Promise<boolean> => {
    setSaveState("saving");
    try {
      setSaveMessage(await action());
      setSaveState("saved");
      return true;
    } catch (err) {
      setSaveState("error");
      setSaveMessage(err instanceof Error ? err.message : "Not saved. Check the connection and try again.");
      return false;
    } finally {
      onRefreshData?.();
    }
  };

  const handleBatchStatus = async (status: "Confirmed" | "Deposit Paid") => {
    // Only the ledger can say a deposit was paid.
    const eligible = selectedRows.filter((r) => r.tripId && (status === "Confirmed" || r.amountPaid > 0));
    const unpaid = selectedRows.length - eligible.length;
    if (eligible.length === 0) {
      setSaveState("error");
      setSaveMessage("None of these guests has a payment on record. Log the payment first.");
      return;
    }
    const noMoney = status === "Confirmed" ? eligible.filter((r) => r.amountPaid <= 0).length : 0;
    const question =
      `Mark ${eligible.length} booking(s) as ${status}?` +
      (noMoney ? `\n\n${noMoney} of them have no payment on record.` : "") +
      (unpaid ? `\n\n${unpaid} unpaid booking(s) will be left as they are.` : "");
    if (!window.confirm(question)) return;
    setBulkBusy(true);
    await runSave(async () => {
      const res = await executeBulkTripAction({
        trip_ids: eligible.map((r) => r.tripId!),
        action: "update_status",
        value: STATUS_CONFIG[status].dbStatus,
      });
      const skipped = res.skipped.map((s) => `${s.client_name} (${s.reason})`).join("; ");
      return `Marked ${res.affected_count} as ${status}.${skipped ? ` Skipped: ${skipped}` : ""}`;
    });
    setBulkBusy(false);
  };

  const handleBatchWaiversSigned = async () => {
    const unsigned = selectedRows.filter((r) => r.tripId && r.waiverStatus === "Pending");
    if (unsigned.length === 0) {
      setSaveState("error");
      setSaveMessage("Every selected guest already has a waiver on record.");
      return;
    }
    const names = unsigned.map((r) => r.name).join(", ");
    if (!window.confirm(`Record a signed waiver for ${names}?\n\nOnly do this if you have each signed copy.`)) return;
    setBulkBusy(true);
    await runSave(async () => {
      const res = await executeCopilotCrmAction({
        form_type: "batch_crm_update",
        action_type: "batch_crm_update",
        fields: { batch_operation: "mark waivers signed", trip_ids: unsigned.map((r) => r.tripId!) },
      });
      if (!res.success) throw new Error(res.summary || "The waivers were not recorded.");
      return `Recorded signed waivers for ${unsigned.length} guest(s).`;
    });
    setBulkBusy(false);
  };

  const handleBatchStageWelcomeEmails = async () => {
    setBulkBusy(true);
    await runSave(async () => {
      const failed: string[] = [];
      for (const r of selectedRows) {
        try {
          if (!r.tripId) throw new Error("No booking");
          await automateCrmTripOutreach(r.tripId, "draft_welcome");
        } catch {
          failed.push(r.name);
        }
      }
      window.dispatchEvent(new Event("drafts-updated"));
      const staged = selectedRows.length - failed.length;
      if (failed.length > 0) throw new Error(`${staged} welcome letter(s) ready for review. Failed: ${failed.join(", ")}`);
      return `${staged} welcome letter(s) ready for review.`;
    });
    setBulkBusy(false);
  };

  const exportCsv = (targetRows: AttendeeRow[], label: string) => {
    downloadCsvRows(
      `KAI_${label}_${officeToday()}.csv`,
      [
        "Guest Name",
        "Email",
        "Sanctuary",
        "Room Tier",
        "Booking Status",
        "Total Price ($)",
        "Amount Paid ($)",
        "Balance Due ($)",
        "Flight Details",
        "Dietary Needs",
        "Health Notes",
      ],
      targetRows.map((r) => [
        r.name,
        r.email,
        r.sanctuaryName,
        r.roomTier,
        r.bookingStatus,
        r.totalPrice,
        r.amountPaid,
        r.balanceDue,
        r.flightDetails || "Not on file",
        r.dietaryNotes || DIET_UNKNOWN,
        r.healthNotes,
      ])
    );
  };

  // Always map live backend `trips` & `clients` so the board is 100% in sync with the database
  // Optimized O(N + M) index lookups (js-set-map-lookups)
  useEffect(() => {
    const clientById = new Map(clients.map((c) => [c.id, c]));
    const clientByEmail = new Map(clients.map((c) => [c.email.toLowerCase().trim(), c]));

    const mappedRows: AttendeeRow[] = trips.map((trip) => {
      // Never matched by name: two guests can share one, and their diets would be swapped.
      const guest =
        (trip.client_id && clientById.get(trip.client_id)) ||
        clientByEmail.get((trip.client_email || "").toLowerCase().trim());
      const bookingStatus = toBookingStatus(trip.status);
      const total = Number(trip.total_investment ?? 0);
      const paid = Number(trip.paid_amount ?? 0);
      const inactive = ["Cancelled", "Medical Freeze", "Postponed"].includes(bookingStatus);
      const waiver = guest?.waiver_status;

      return {
        id: trip.id,
        clientId: guest?.id || trip.client_id,
        tripId: trip.id,
        crmTripId: trip.crm_trip_id,
        name: trip.client_name || guest?.full_name || "Name missing",
        email: realEmail(trip.client_email || guest?.email),
        phone: trip.client_phone || guest?.phone || "",
        sanctuarySlug: trip.sanctuary_slug,
        sanctuaryName: sanctuaryOptions.find((s) => sameSlug(s.slug, trip.sanctuary_slug))?.name || trip.title,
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

    setRows(mappedRows);
  }, [clients, trips, sanctuaryOptions]);

  // Listen for Copilot lens filter commands
  useEffect(() => {
    const handleCrmCmd = (e: Event) => {
      const ce = e as CustomEvent<Record<string, any>>;
      const lens = ce.detail?.lens;
      if (
        lens === "ALL" ||
        lens === "ALERTS" ||
        lens === "BALANCE_DUE" ||
        lens === "MISSING_FLIGHT" ||
        lens === "PENDING_CLEARANCE"
      ) {
        setActiveLens(lens);
      }
    };
    window.addEventListener("kai:crm:command", handleCrmCmd);
    return () => window.removeEventListener("kai:crm:command", handleCrmCmd);
  }, []);

  /** Saves the one field that changed. Sending the whole row would write display defaults over real data. */
  const saveRow = async (row: AttendeeRow, changes: Partial<AttendeeRow>, action: () => Promise<unknown>) => {
    setRows((prev) => prev.map((r) => (r.id === row.id ? { ...r, ...changes } : r)));
    const saved = await runSave(async () => {
      await action();
      return `Saved ${row.name}`;
    });
    if (!saved) setRows((prev) => prev.map((r) => (r.id === row.id ? row : r)));
  };

  const handleStatusChange = (row: AttendeeRow, status: BookingStatus) => {
    const warning =
      status === "Cancelled"
        ? `Cancel ${row.name}'s booking? Their place goes back on sale.`
        : status === "Medical Freeze"
          ? `Put ${row.name} on a medical freeze? They leave the active roster until someone clears them.`
          : (status === "Deposit Paid" || status === "Confirmed") && row.amountPaid <= 0
            ? `${row.name} has no payment on record. Mark as ${status} anyway?`
            : row.bookingStatus === "Medical Freeze"
              ? `${row.name} is on a medical freeze. Move them back to ${status}?`
              : null;
    if (warning && !window.confirm(warning)) return;
    void saveRow(row, { bookingStatus: status }, () =>
      updateCrmTripItinerary(row.id, { status: STATUS_CONFIG[status].dbStatus })
    );
  };

  const handleRetreatChange = (row: AttendeeRow, slug: string) => {
    const target = cohorts.find((c) => c.slug === slug);
    if (!target) return;
    const spots = target.spots_remaining > 0 ? `${target.spots_remaining} place(s) are open.` : "That retreat is FULL.";
    if (
      !window.confirm(
        `Move ${row.name} to ${target.title} (${target.dates})?\n\n${spots} The price, payments and flight stay as they are.`
      )
    ) {
      return;
    }
    void saveRow(row, { sanctuarySlug: slug, sanctuaryName: target.title, checkInDate: target.dates }, () =>
      updateCrmTripItinerary(row.id, { sanctuary_slug: slug, title: target.title, dates: target.dates })
    );
  };

  const handlePaidCorrection = (row: AttendeeRow, input: string) => {
    const paid = Number(input);
    if (input === "" || !Number.isFinite(paid) || paid < 0) {
      setSaveState("error");
      setSaveMessage("Enter the total paid as a number, zero or more.");
      return;
    }
    const change = Math.round((paid - row.amountPaid) * 100) / 100;
    if (
      !window.confirm(
        `Correct ${row.name}'s total paid from ${usd(row.amountPaid)} to ${usd(paid)}?\n\n` +
          `This adds a ${change < 0 ? "-" : "+"}${usd(Math.abs(change))} adjustment to the ledger. ` +
          "For a new payment, use the amount due link instead, so its method and reference are kept."
      )
    ) {
      return;
    }
    void saveRow(row, { amountPaid: paid, balanceDue: Math.max(0, row.totalPrice - paid) }, async () => {
      const res = await executeCopilotCrmAction({
        form_type: "crm_mutation",
        action_type: "update_crm_record",
        target_id: row.crmTripId || row.id,
        fields: { amount_paid: paid },
      });
      if (!res.success) throw new Error(res.summary || "The amount was not saved.");
    });
  };

  const quickCohort = cohorts.find((c) => c.slug === quickSanctuary) || cohorts[0];
  const quickTotalPlaceholder = quickCohort?.room_tiers.find((tier) => tier.name === quickRoom)?.price;

  const handleQuickAddSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (addingGuest || !quickCohort) return;
    const total = Number(quickTotal);
    const paid = Number(quickPaid || 0);
    if (!(total > 0) || !(paid >= 0) || paid > total) {
      setSaveState("error");
      setSaveMessage("Enter the total price, and a paid amount no larger than it.");
      return;
    }

    setAddingGuest(true);
    const saved = await runSave(async () => {
      // An existing guest is matched by email and keeps their profile as it is.
      await createCrmTrip({
        client_name: quickName.trim(),
        client_email: quickEmail.trim().toLowerCase(),
        sanctuary_slug: quickCohort.slug,
        title: quickCohort.title,
        dates: quickCohort.dates,
        room_tier: quickRoom,
        total_investment: total,
        ...(paid > 0 ? { initial_amount_paid: paid } : {}),
      });
      return `Added ${quickName.trim()} as ${paid > 0 ? "a paid booking" : "a proposal, with nothing paid yet"}`;
    });
    if (saved) {
      setQuickName("");
      setQuickEmail("");
      setQuickTotal("");
      setQuickPaid("");
      setShowQuickAdd(false);
    }
    setAddingGuest(false);
  };

  // Delete row from UI and Backend CRM (respects Financial Audit Guard for paid bookings)
  const handleDeleteRow = async (row: AttendeeRow) => {
    if (!confirm(`Remove ${row.name}'s booking from the CRM?`)) return;
    setSaveState("saving");
    try {
      const res = await executeCopilotCrmAction({
        form_type: "crm_mutation",
        action_type: "delete_crm_record",
        target_id: row.crmTripId || row.tripId,
        fields: {
          client_name: row.name,
          target_id: row.crmTripId || row.tripId,
        },
      });
      if (res && res.success === false) {
        setSaveState("error");
        setSaveMessage(res.summary || `Cannot delete ${row.name}'s paid booking. Use Cancel instead.`);
        return;
      }
      setRows((prev) => prev.filter((r) => r.id !== row.id));
      setSaveState("saved");
      setSaveMessage(`Removed ${row.name}`);
      onRefreshData?.();
    } catch (err) {
      console.error("Failed to delete CRM trip:", err);
      setSaveState("error");
      setSaveMessage(err instanceof Error ? err.message : "Could not remove booking.");
    }
  };

  const handlePrintDossier = (row: AttendeeRow) => {
    const cleared = row.medicalClearance === "Cleared";
    printGuestClinicalDossier({
      client_name: row.name,
      sanctuary: row.sanctuaryName,
      room_tier: row.roomTier,
      overall_severity: cleared ? "CLEARED" : `HOLD: ${row.medicalClearance}`,
      blocked_modalities: cleared ? [] : ["All bodywork and movement sessions, until cleared"],
      clinical_findings: [
        {
          category: "Medical clearance",
          rule: row.medicalClearance,
          safe_alternative: cleared ? "None needed" : "No bodywork or movement sessions until a nurse clears this guest",
        },
        {
          category: "Dietary",
          rule: row.dietaryNotes || DIET_UNKNOWN,
          safe_alternative: "Confirm with the guest and the chef before arrival",
        },
        ...(row.healthNotes
          ? [{ category: "Health notes", rule: row.healthNotes, safe_alternative: "Share with the host nurse" }]
          : []),
        {
          category: "Arrival flight",
          rule: row.flightDetails || "Not on file",
          safe_alternative: row.checkInDate,
        },
      ],
      dietary_notes: row.dietaryNotes || DIET_UNKNOWN,
      deterministic_hash: `GUEST-${row.id.slice(0, 8)}`,
    });
  };

  const filteredRows = useMemo(() => {
    const res = rows.filter((r: AttendeeRow) => {
      const q = (deferredSearchQuery || "").toLowerCase();
      const matchesSearch =
        !q ||
        r.name.toLowerCase().includes(q) ||
        r.email.toLowerCase().includes(q) ||
        (r.phone && r.phone.toLowerCase().includes(q)) ||
        r.sanctuaryName.toLowerCase().includes(q) ||
        r.roomTier.toLowerCase().includes(q) ||
        (r.roomNumber && r.roomNumber.toLowerCase().includes(q)) ||
        r.dietaryNotes.toLowerCase().includes(q) ||
        r.healthNotes.toLowerCase().includes(q) ||
        r.flightDetails.toLowerCase().includes(q) ||
        r.bookingStatus.toLowerCase().includes(q);

      const matchesDest =
        destinationFilter === "ALL" || sameSlug(r.sanctuarySlug, destinationFilter);

      const matchesStatus =
        statusFilter === "ALL" || r.bookingStatus === statusFilter;

      const matchesLens =
        activeLens === "ALL" ||
        (activeLens === "ALERTS" && hasDietAlert(r)) ||
        (activeLens === "BALANCE_DUE" && owesBalance(r)) ||
        (activeLens === "MISSING_FLIGHT" && lacksFlight(r)) ||
        (activeLens === "PENDING_CLEARANCE" && lacksClearance(r));

      return matchesSearch && matchesDest && matchesStatus && matchesLens;
    });

    res.sort((a, b) => {
      let cmp = 0;
      if (sortField === "totalPrice" || sortField === "amountPaid" || sortField === "balanceDue") {
        cmp = (a[sortField] || 0) - (b[sortField] || 0);
      } else {
        const valA = (a[sortField] || "").toLowerCase();
        const valB = (b[sortField] || "").toLowerCase();
        cmp = valA.localeCompare(valB);
      }
      return sortOrder === "asc" ? cmp : -cmp;
    });

    return res;
  }, [rows, deferredSearchQuery, destinationFilter, statusFilter, activeLens, sortField, sortOrder]);

  const handleCopyEmails = async () => {
    const emails = [...new Set(filteredRows.filter((r) => !isInactiveRow(r)).map((r) => r.email).filter(Boolean))];
    await navigator.clipboard.writeText(emails.join(", "));
    setSaveState("saved");
    setSaveMessage(`Copied ${emails.length} email address(es)`);
  };

  const handleToggleSelectAll = () => {
    if (filteredRows.length > 0 && filteredRows.every((r) => selectedRowIds.has(r.id))) {
      setSelectedRowIds(new Set());
    } else {
      setSelectedRowIds(new Set(filteredRows.map((r) => r.id)));
    }
  };

  // Quotes and waitlisted guests owe nothing yet, so they stay out of the money totals and the printed sheets.
  const travellingRows = filteredRows.filter(isBookedRow);
  const activeFilteredRows = filteredRows.filter(
    (r) => isBookedRow(r) || (r.amountPaid > 0 && !isInactiveRow(r))
  );
  const totalAttendees = filteredRows.length;
  const totalBilled = activeFilteredRows.reduce((sum, r) => sum + r.totalPrice, 0);
  const totalCollected = activeFilteredRows.reduce((sum, r) => sum + r.amountPaid, 0);
  const totalOutstanding = activeFilteredRows.reduce((sum, r) => sum + r.balanceDue, 0);

  return (
    <div className="space-y-3">
      {/* Collapsible Quick Add Row Form (opens only when "+ Row" is clicked) */}
      {showQuickAdd && (
        <form
          onSubmit={handleQuickAddSubmit}
          className="bg-white rounded-xl border border-[#E5DDD0] p-4 shadow-xs space-y-3 animate-in fade-in"
        >
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <UserPlus className="w-4 h-4 text-[#2D3E35]" />
              <span className="text-xs font-bold uppercase tracking-wider text-[#2D3E35]">
                Quick Add Guest &amp; Booking
              </span>
            </div>
            <button
              type="button"
              onClick={() => setShowQuickAdd(false)}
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
                value={quickName}
                onChange={(e) => setQuickName(e.target.value)}
                placeholder="e.g. Aria Montgomery"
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
                value={quickEmail}
                onChange={(e) => setQuickEmail(e.target.value)}
                placeholder="Guest's own address"
                className="w-full px-3 py-1.5 text-xs rounded-lg border border-[#E5DDD0] bg-[#FAF7F2] focus:bg-white focus:outline-none focus:ring-1 focus:ring-[#2D3E35]"
              />
            </div>

            <div>
              <label className="block text-[10px] font-semibold uppercase text-[#5C6B5E] mb-1">
                Sanctuary
              </label>
              <select
                value={quickCohort?.slug || ""}
                onChange={(e) => setQuickSanctuary(e.target.value)}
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
                Suite / Room Tier
              </label>
              <select
                value={quickRoom}
                onChange={(e) => setQuickRoom(e.target.value)}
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
                  value={quickTotal}
                  onChange={(e) => setQuickTotal(e.target.value)}
                  placeholder={quickTotalPlaceholder ? String(quickTotalPlaceholder) : "Price"}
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
                  value={quickPaid}
                  onChange={(e) => setQuickPaid(e.target.value)}
                  className="w-full px-2 py-1.5 text-xs rounded-lg border border-[#E5DDD0] bg-[#FAF7F2] text-[#2D3E35] focus:bg-white focus:outline-none"
                />
              </div>
            </div>

            <button
              type="submit"
              disabled={addingGuest || !quickName.trim() || !quickEmail.trim() || !quickCohort}
              className="inline-flex items-center justify-center gap-1.5 px-4 py-1.5 bg-[#2D3E35] hover:bg-[#1f2c25] disabled:opacity-50 text-white text-xs font-bold rounded-lg shadow-xs transition-colors cursor-pointer h-[32px]"
            >
              <Plus className="w-4 h-4 text-emerald-400" />
              <span>{addingGuest ? "Adding…" : "Add Guest"}</span>
            </button>
          </div>
        </form>
      )}

      {/* Single Compact Filter & Actions Toolbar */}
      <div className="bg-white rounded-xl border border-[#E5DDD0] p-3 space-y-2.5">
        <div className="flex flex-col md:flex-row items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2 w-full md:w-auto flex-1">
            <div className="relative flex-1 min-w-[200px] max-w-xs">
              <Search className="w-3.5 h-3.5 text-[#5C6B5E] absolute left-3 top-2.5" />
              <input
                ref={searchInputRef}
                type="text"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Search guests, flights, rooms, diet… (/)"
                className="w-full pl-9 pr-8 py-1.5 text-xs bg-[#FAF7F2] border border-[#E5DDD0] rounded-lg focus:bg-white focus:outline-none focus:ring-1 focus:ring-[#2D3E35]"
              />
              {searchQuery && (
                <button
                  type="button"
                  onClick={() => setSearchQuery("")}
                  className="absolute right-2.5 top-2.5 text-[#5C6B5E] hover:text-[#2D3E35] cursor-pointer"
                  title="Clear search"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              )}
            </div>

            <select
              value={destinationFilter}
              onChange={(e) => setDestinationFilter(e.target.value)}
              className="text-xs bg-[#FAF7F2] border border-[#E5DDD0] rounded-lg px-2.5 py-1.5 text-[#2D3E35] focus:outline-none cursor-pointer"
            >
              <option value="ALL">All Cohorts</option>
              {sanctuaryOptions.map((s) => (
                <option key={s.slug} value={s.slug}>
                  {s.name.split("(")[0].trim()}
                </option>
              ))}
            </select>

            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              className="text-xs bg-[#FAF7F2] border border-[#E5DDD0] rounded-lg px-2.5 py-1.5 text-[#2D3E35] focus:outline-none cursor-pointer"
            >
              <option value="ALL">All Statuses</option>
              {BOOKING_STATUSES.map((status) => (
                <option key={status} value={status}>
                  {status}
                </option>
              ))}
            </select>

            {saveState === "saving" && (
              <span className="text-[11px] text-amber-700 flex items-center gap-1">
                <RefreshCw className="w-3 h-3 animate-spin" /> Saving…
              </span>
            )}
            {saveState === "saved" && (
              <span role="status" className="text-[11px] text-emerald-700 flex items-center gap-1">
                <CheckCircle2 className="w-3 h-3" /> {saveMessage || "Saved"}
              </span>
            )}
            {saveState === "error" && (
              <span role="alert" className="text-[11px] text-rose-700 font-semibold flex items-center gap-1">
                <AlertCircle className="w-3 h-3 shrink-0" /> {saveMessage || "Not saved"}
              </span>
            )}
          </div>

          <div className="flex items-center gap-1.5 relative">
            <button
              type="button"
              onClick={() => setShowQuickAdd((prev) => !prev)}
              className="inline-flex items-center gap-1 px-2.5 py-1.5 bg-[#2D3E35] hover:bg-[#1f2c25] text-white text-xs font-semibold rounded-lg transition-colors cursor-pointer"
            >
              <Plus className="w-3.5 h-3.5 text-emerald-300" />
              <span>Row</span>
            </button>

            <button
              type="button"
              onClick={() => setShowExportMenu((prev) => !prev)}
              className="inline-flex items-center gap-1.5 px-2.5 py-1.5 bg-[#FAF7F2] hover:bg-[#F2ECE4] text-[#2D3E35] border border-[#E5DDD0] text-xs font-semibold rounded-lg transition-colors cursor-pointer"
            >
              <Download className="w-3.5 h-3.5 text-[#5C6B5E]" />
              <span>Export</span>
            </button>

            {showExportMenu && (
              <div className="absolute right-0 top-9 w-52 rounded-xl bg-white border border-[#E5DDD0] shadow-lg p-1.5 z-30 text-xs space-y-0.5">
                <button
                  type="button"
                  onClick={() => {
                    setShowExportMenu(false);
                    exportCsv(filteredRows, "Guests");
                  }}
                  className="w-full text-left px-2.5 py-1.5 rounded-lg hover:bg-[#FAF7F2] text-[#2D3E35] flex items-center gap-2 cursor-pointer"
                >
                  <Download className="w-3.5 h-3.5 text-[#5C6B5E]" />
                  <span>Export CSV</span>
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setShowExportMenu(false);
                    const target = selectedRowIds.size > 0
                      ? travellingRows.filter((r) => selectedRowIds.has(r.id))
                      : travellingRows;
                    const matchedCohort = cohorts.find((c) => c.slug === destinationFilter);
                    printResortRoomingList({
                      resortName: matchedCohort?.resort_name || "All retreats",
                      sanctuaryName:
                        matchedCohort?.title ||
                        (destinationFilter !== "ALL" ? destinationFilter : "KAI Wellness Retreats"),
                      dates: matchedCohort?.dates || "All dates",
                      groupCode: "KAI-GTC-BLOCK",
                      rows: target.map((r) => ({
                        legalName: r.name,
                        email: r.email,
                        roomTier: r.roomTier,
                        roomNumber: r.roomNumber,
                        companionName: r.companionName,
                        checkIn: r.checkInDate,
                        flightDetails: r.flightDetails || "Not on file",
                        dietaryNotes: careNotes(r.dietaryNotes, r.allergyNotes) || DIET_UNKNOWN,
                        waiverStatus: r.waiverStatus,
                        readinessScore: r.readinessScore,
                      })),
                    });
                  }}
                  className="w-full text-left px-2.5 py-1.5 rounded-lg hover:bg-[#FAF7F2] text-[#2D3E35] flex items-center gap-2 cursor-pointer"
                >
                  <FileText className="w-3.5 h-3.5 text-emerald-700" />
                  <span>Resort Rooming List</span>
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setShowExportMenu(false);
                    printCohortManifest({
                      title: "Kitchen Dietary & Allergy Sheet",
                      dates: "Active Retreat Service",
                      location: destinationFilter !== "ALL" ? destinationFilter : "Retreat Kitchen",
                      capacity: travellingRows.length,
                      guests: travellingRows.map((r) => ({
                        guest_name: r.name,
                        room_tier: r.roomTier,
                        dietary_notes: careNotes(r.dietaryNotes, r.allergyNotes) || DIET_UNKNOWN,
                        clinical_flags: [
                          ...(r.clinicalFlags || []).filter((flag) => !flag.startsWith("MEDICAL_")),
                          ...(hasDietAlert(r) ? ["SPECIAL_DIET"] : []),
                        ],
                        flight: r.flightDetails || "Not on file",
                        arrival: r.checkInDate,
                      })),
                      kitchen_protocols: [
                        "Separate prep surfaces for gluten-free and severe nut allergies.",
                        "Confirm all guest dietary notes prior to welcome dinner.",
                      ],
                    });
                  }}
                  className="w-full text-left px-2.5 py-1.5 rounded-lg hover:bg-[#FAF7F2] text-[#2D3E35] flex items-center gap-2 cursor-pointer"
                >
                  <Utensils className="w-3.5 h-3.5 text-amber-700" />
                  <span>Kitchen Dietary Sheet</span>
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setShowExportMenu(false);
                    printCohortManifest({
                      title: "Airport Transfer & Flight Arrival Sheet",
                      dates: "Inbound & Outbound Transfers",
                      location: destinationFilter !== "ALL" ? destinationFilter : "Gateway Airport",
                      capacity: travellingRows.length,
                      guests: travellingRows.map((r) => ({
                        guest_name: r.name,
                        room_tier: r.roomTier,
                        dietary_notes: r.dietaryNotes || DIET_UNKNOWN,
                        flight: r.flightDetails || "Not on file: ask guest",
                        arrival: r.checkInDate,
                      })),
                      kitchen_protocols: ["Private airport pickup with direct resort transfer."],
                    });
                  }}
                  className="w-full text-left px-2.5 py-1.5 rounded-lg hover:bg-[#FAF7F2] text-[#2D3E35] flex items-center gap-2 cursor-pointer"
                >
                  <Plane className="w-3.5 h-3.5 text-blue-700" />
                  <span>Airport Driver Sheet</span>
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setShowExportMenu(false);
                    handleCopyEmails();
                  }}
                  className="w-full text-left px-2.5 py-1.5 rounded-lg hover:bg-[#FAF7F2] text-[#2D3E35] flex items-center gap-2 cursor-pointer"
                >
                  <Copy className="w-3.5 h-3.5 text-[#5C6B5E]" />
                  <span>Copy Guest Emails</span>
                </button>
              </div>
            )}
          </div>
        </div>

        {/* Slim Filter Lenses + Chaser Trigger */}
        <div className="flex flex-wrap items-center justify-between gap-2 pt-1.5 border-t border-[#E5DDD0]/70">
          <div className="flex items-center gap-1.5 flex-wrap">
            <button
              type="button"
              onClick={() => setActiveLens("ALL")}
              className={`px-2.5 py-1 rounded-md text-[11px] font-semibold transition-all cursor-pointer ${activeLens === "ALL"
                ? "bg-[#2D3E35] text-[#FAF7F2]"
                : "bg-[#FAF7F2] text-[#2D3E35] hover:bg-[#F2ECE4]"
                }`}
            >
              All ({rows.length})
            </button>
            <button
              type="button"
              onClick={() => setActiveLens("BALANCE_DUE")}
              className={`px-2.5 py-1 rounded-md text-[11px] font-semibold transition-all cursor-pointer ${activeLens === "BALANCE_DUE"
                ? "bg-[#C07D63] text-white"
                : "bg-[#FAF7F2] text-[#5C6B5E] hover:text-[#2D3E35]"
                }`}
            >
              Balances ({balanceDueCount})
            </button>
            <button
              type="button"
              onClick={() => setActiveLens("MISSING_FLIGHT")}
              className={`px-2.5 py-1 rounded-md text-[11px] font-semibold transition-all cursor-pointer ${activeLens === "MISSING_FLIGHT"
                ? "bg-blue-800 text-white"
                : "bg-[#FAF7F2] text-[#5C6B5E] hover:text-[#2D3E35]"
                }`}
            >
              Flights ({missingFlightCount})
            </button>
            <button
              type="button"
              onClick={() => setActiveLens("PENDING_CLEARANCE")}
              className={`px-2.5 py-1 rounded-md text-[11px] font-semibold transition-all cursor-pointer ${activeLens === "PENDING_CLEARANCE"
                ? "bg-rose-700 text-white"
                : "bg-[#FAF7F2] text-[#5C6B5E] hover:text-[#2D3E35]"
                }`}
            >
              Clearance ({pendingClearanceCount})
            </button>
            <button
              type="button"
              onClick={() => setActiveLens("ALERTS")}
              className={`px-2.5 py-1 rounded-md text-[11px] font-semibold transition-all cursor-pointer ${activeLens === "ALERTS"
                ? "bg-amber-800 text-white"
                : "bg-[#FAF7F2] text-[#5C6B5E] hover:text-[#2D3E35]"
                }`}
            >
              Dietary ({dietAlertCount})
            </button>
          </div>

          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={() => setShowAutoChasePanel((prev) => !prev)}
              className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-md text-[11px] font-semibold transition cursor-pointer border ${showAutoChasePanel
                ? "bg-[#2D3E35] text-[#FAF7F2] border-[#2D3E35]"
                : "bg-amber-50 hover:bg-amber-100 text-amber-900 border-amber-200"
                }`}
            >
              <Sparkles className="w-3 h-3 text-amber-600" />
              <span>Chase Missing ({needsChaseRows.length})</span>
            </button>
          </div>
        </div>

        {/* Auto-Chase Missing Items 1-Click Outreach Panel */}
        {showAutoChasePanel && (
          <div className="rounded-xl border border-amber-300 bg-amber-50/70 p-3.5 space-y-3 animate-in fade-in text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-amber-200 pb-2.5">
              <div className="flex items-center gap-2">
                <Sparkles className="w-4 h-4 text-amber-700" />
                <span className="font-bold text-[#2D3E35]">
                  Pre-Departure Readiness &amp; 1-Click Chaser Batches
                </span>
                <span className="rounded-full bg-white border border-amber-300 px-2 py-0.5 text-[10px] font-bold text-amber-900">
                  Avg Readiness:{" "}
                  {activeFilteredRows.length > 0
                    ? Math.round(
                      activeFilteredRows.reduce((s, r) => s + (r.readinessScore ?? 0), 0) /
                      activeFilteredRows.length
                    )
                    : 100}
                  %
                </span>
              </div>
              <div className="flex items-center gap-2 flex-wrap">
                <select
                  value={chaserMilestone}
                  onChange={(e) => setChaserMilestone(e.target.value as "T-60" | "T-30" | "T-14" | "T-7")}
                  className="px-2 py-1 rounded-md border border-amber-300 bg-white text-[#2D3E35] text-[11px] font-semibold cursor-pointer"
                >
                  <option value="T-60">T-60 Days (Deposit &amp; Passport)</option>
                  <option value="T-30">T-30 Days (70% Balance &amp; Flights)</option>
                  <option value="T-14">T-14 Days (Waivers &amp; Dietary)</option>
                  <option value="T-7">T-7 Days (Final Arrival Pass)</option>
                </select>
                <button
                  type="button"
                  disabled={stagingChaserBatch}
                  onClick={async () => {
                    const chosen = selectedRowIds.size > 0 ? selectedRows : needsChaseRows;
                    const byRetreat = new Map<string, string[]>();
                    for (const r of chosen) {
                      if (!isBookedRow(r)) continue;
                      if (destinationFilter !== "ALL" && !sameSlug(r.sanctuarySlug, destinationFilter)) continue;
                      byRetreat.set(r.sanctuarySlug, [...(byRetreat.get(r.sanctuarySlug) || []), r.id]);
                    }
                    setStagingChaserBatch(true);
                    await runSave(async () => {
                      let staged = 0;
                      let ready = 0;
                      let waiting = 0;
                      for (const [slug, trip_ids] of byRetreat) {
                        const res = await stageCohortChaserBatch(slug, { milestone: chaserMilestone, trip_ids });
                        staged += res.staged_count;
                        ready += res.skipped_ready_count;
                        waiting += res.skipped_pending_count;
                      }
                      window.dispatchEvent(new Event("drafts-updated"));
                      return (
                        `${staged} ${chaserMilestone} reminder(s) ready for review` +
                        (waiting ? `, ${waiting} already waiting there` : "") +
                        (ready ? `, ${ready} guest(s) need nothing` : "")
                      );
                    });
                    setStagingChaserBatch(false);
                  }}
                  className="px-2.5 py-1 rounded-md bg-[#2D3E35] hover:bg-[#1f2c25] disabled:opacity-50 text-white text-[11px] font-semibold cursor-pointer"
                >
                  {stagingChaserBatch ? "Staging..." : `Stage ${chaserMilestone} Chaser Drafts`}
                </button>
                <button
                  type="button"
                  onClick={() => setShowAutoChasePanel(false)}
                  className="text-[#5C6B5E] hover:text-[#2D3E35] font-semibold cursor-pointer"
                >
                  Hide
                </button>
              </div>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-2.5">
              {needsChaseRows
                .slice(0, 6)
                .map((r) => {
                  const missingList: string[] = [];
                  if (owesBalance(r)) missingList.push(`${usd(r.balanceDue)} balance`);
                  if (lacksFlight(r)) missingList.push("flight number");
                  if (lacksWaiver(r)) missingList.push("waiver");
                  const checkInPath = `/my-retreat?ref=${encodeURIComponent(r.crmTripId || r.id)}`;
                  const message =
                    `Hi ${r.name.split(" ")[0]}, a quick check-in from KAI about ${r.sanctuaryName.split("(")[0].trim()}. ` +
                    `Could you send us your ${missingList.join(" and ")} here: ${window.location.origin}${checkInPath} ? Thank you!`;
                  const whatsApp = whatsAppLink(r.phone, message);
                  return (
                    <div
                      key={r.id}
                      className="rounded-lg bg-white border border-[#E5DDD0] p-2.5 flex items-center justify-between gap-2"
                    >
                      <div className="min-w-0">
                        <div className="font-bold text-[#2D3E35] truncate">{r.name}</div>
                        <div className="text-[11px] text-amber-900 truncate">
                          Needs: <strong>{missingList.join(", ")}</strong>
                        </div>
                      </div>
                      <div className="flex items-center gap-1 shrink-0">
                        <a
                          href={checkInPath}
                          className="px-2 py-1 rounded bg-[#2D3E35] hover:bg-[#1f2c25] text-[#FAF7F2] text-[10px] font-bold"
                          title="Open the guest's own check-in page"
                        >
                          Pass
                        </a>
                        {whatsApp && (
                          <a
                            href={whatsApp}
                            target="_blank"
                            rel="noreferrer"
                            className="px-2 py-1 rounded bg-emerald-50 hover:bg-emerald-100 text-emerald-900 border border-emerald-200 text-[10px] font-bold"
                          >
                            WhatsApp
                          </a>
                        )}
                        {r.email && (
                          <a
                            href={`mailto:${r.email}?subject=${encodeURIComponent("Your KAI retreat: a quick check-in")}&body=${encodeURIComponent(message)}`}
                            className="px-2 py-1 rounded bg-[#FAF7F2] hover:bg-[#F2ECE4] text-[#2D3E35] border border-[#E5DDD0] text-[10px] font-semibold"
                          >
                            Email
                          </a>
                        )}
                      </div>
                    </div>
                  );
                })}
            </div>
          </div>
        )}

        {/* Multi-Select Floating Batch Actions Bar */}
        {selectedRowIds.size > 0 && (
          <div className="bg-[#2D3E35] text-[#FAF7F2] p-2.5 px-4 rounded-xl shadow-lg border border-[#3E5246] flex flex-wrap items-center justify-between gap-3 animate-in fade-in slide-in-from-top-1 text-xs">
            <div className="flex items-center gap-2">
              <span className="font-bold bg-[#FAF7F2]/20 px-2 py-0.5 rounded-full text-[11px]">
                {selectedRowIds.size} Selected
              </span>
              <span className="text-[#FAF7F2]/80">Batch concierge actions:</span>
            </div>
            <div className="flex items-center gap-2 flex-wrap">
              <button
                type="button"
                disabled={bulkBusy}
                onClick={() => handleBatchStatus("Confirmed")}
                className="px-2.5 py-1 bg-emerald-700 hover:bg-emerald-600 rounded-md font-semibold text-white transition-colors cursor-pointer"
              >
                Mark as Confirmed
              </button>
              <button
                type="button"
                disabled={bulkBusy}
                onClick={() => handleBatchStatus("Deposit Paid")}
                className="px-2.5 py-1 bg-white/10 hover:bg-white/20 rounded-md font-semibold text-white transition-colors cursor-pointer"
              >
                Mark as Deposit Paid
              </button>
              <button
                type="button"
                disabled={bulkBusy}
                onClick={handleBatchWaiversSigned}
                className="px-2.5 py-1 bg-white/10 hover:bg-white/20 rounded-md font-semibold text-white transition-colors cursor-pointer"
              >
                Waivers Signed
              </button>
              <button
                type="button"
                disabled={bulkBusy}
                onClick={handleBatchStageWelcomeEmails}
                className="px-2.5 py-1 bg-white/10 hover:bg-white/20 rounded-md font-semibold text-white transition-colors cursor-pointer"
              >
                Stage Welcome Emails ({selectedRowIds.size})
              </button>
              <button
                type="button"
                onClick={() => exportCsv(selectedRows, "Selected_Guests")}
                className="px-2.5 py-1 bg-white/10 hover:bg-white/20 rounded-md font-semibold text-white transition-colors cursor-pointer"
              >
                Export CSV
              </button>
              <div className="inline-flex items-center gap-1 bg-white/10 rounded-md px-1.5 py-0.5">
                <select
                  value={bulkHost}
                  onChange={(e) => setBulkHost(e.target.value)}
                  className="bg-transparent text-white text-[11px] font-semibold focus:outline-none cursor-pointer"
                >
                  <option value="Kareena Islam" className="text-[#2D3E35]">Host: Kareena</option>
                  <option value="Armaan Islam" className="text-[#2D3E35]">Host: Armaan</option>
                </select>
                <button
                  type="button"
                  disabled={bulkBusy}
                  onClick={async () => {
                    setBulkBusy(true);
                    await runSave(async () => {
                      const res = await executeBulkTripAction({
                        trip_ids: selectedTripIds,
                        action: "assign_host",
                        value: bulkHost,
                      });
                      return `Assigned ${bulkHost} to ${res.affected_count} guest(s)`;
                    });
                    setBulkBusy(false);
                  }}
                  className="px-2 py-0.5 bg-amber-500/80 hover:bg-amber-500 text-[#2D3E35] rounded text-[10px] font-bold cursor-pointer"
                >
                  Assign
                </button>
              </div>
              <button
                type="button"
                onClick={() => setShowBulkBroadcast((prev) => !prev)}
                className="px-2.5 py-1 bg-white/10 hover:bg-white/20 rounded-md font-semibold text-white transition-colors cursor-pointer"
              >
                Stage Group Note
              </button>
              <button
                type="button"
                onClick={() => setSelectedRowIds(new Set())}
                className="px-2 py-1 text-stone-300 hover:text-white text-[11px] cursor-pointer"
              >
                Deselect All
              </button>
            </div>
            {showBulkBroadcast && (
              <div className="w-full pt-2 mt-1 border-t border-white/15 flex flex-wrap items-center gap-2">
                <input
                  type="text"
                  value={bulkBroadcastMsg}
                  onChange={(e) => setBulkBroadcastMsg(e.target.value)}
                  placeholder="Write announcement to stage as drafts for selected guests..."
                  className="flex-1 min-w-[220px] px-3 py-1.5 rounded-md bg-white text-[#2D3E35] text-xs focus:outline-none"
                />
                <button
                  type="button"
                  disabled={bulkBusy || !bulkBroadcastMsg.trim()}
                  onClick={async () => {
                    setBulkBusy(true);
                    const saved = await runSave(async () => {
                      const res = await executeBulkTripAction({
                        trip_ids: selectedTripIds,
                        action: "stage_broadcast",
                        message: bulkBroadcastMsg.trim(),
                      });
                      window.dispatchEvent(new Event("drafts-updated"));
                      return `${res.staged_draft_ids.length} group note(s) ready for review`;
                    });
                    if (saved) {
                      setBulkBroadcastMsg("");
                      setShowBulkBroadcast(false);
                    }
                    setBulkBusy(false);
                  }}
                  className="px-3 py-1.5 bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-white rounded-md font-bold text-xs cursor-pointer"
                >
                  Stage {selectedRowIds.size} Draft(s)
                </button>
              </div>
            )}
          </div>
        )}

        {/* Clean 8-Column K.I.S.S. Table with Multi-Select */}
        <div className="overflow-x-auto rounded-lg border border-[#E5DDD0]">
          <table className="w-full text-left text-xs border-collapse">
            <thead>
              <tr className="bg-[#F7F4EE] text-[#5C6B5E] font-semibold border-b border-[#E5DDD0] text-[11px]">
                <th className="py-2.5 px-3 w-8 text-center">
                  <input
                    type="checkbox"
                    checked={filteredRows.length > 0 && filteredRows.every((r) => selectedRowIds.has(r.id))}
                    onChange={handleToggleSelectAll}
                    className="rounded border-[#E5DDD0] text-[#2D3E35] focus:ring-[#2D3E35] cursor-pointer"
                    title="Select All Displayed Rows"
                  />
                </th>
                <th
                  onClick={() => handleSort("name")}
                  className="py-2.5 px-3 cursor-pointer select-none hover:text-[#2D3E35] transition-colors"
                  title="Click to sort by Guest Name"
                >
                  <span className="inline-flex items-center">
                    <span>Guest &amp; Email</span>
                    {renderSortIcon("name")}
                  </span>
                </th>
                <th
                  onClick={() => handleSort("sanctuaryName")}
                  className="py-2.5 px-3 cursor-pointer select-none hover:text-[#2D3E35] transition-colors"
                  title="Click to sort by Sanctuary"
                >
                  <span className="inline-flex items-center">
                    <span>Sanctuary</span>
                    {renderSortIcon("sanctuaryName")}
                  </span>
                </th>
                <th
                  onClick={() => handleSort("roomTier")}
                  className="py-2.5 px-3 cursor-pointer select-none hover:text-[#2D3E35] transition-colors"
                  title="Click to sort by Suite / Room Tier"
                >
                  <span className="inline-flex items-center">
                    <span>Suite / Room Tier</span>
                    {renderSortIcon("roomTier")}
                  </span>
                </th>
                <th
                  onClick={() => handleSort("bookingStatus")}
                  className="py-2.5 px-3 w-36 cursor-pointer select-none hover:text-[#2D3E35] transition-colors"
                  title="Click to sort by Booking Status"
                >
                  <span className="inline-flex items-center">
                    <span>Status</span>
                    {renderSortIcon("bookingStatus")}
                  </span>
                </th>
                <th
                  onClick={() => handleSort("balanceDue")}
                  className="py-2.5 px-3 text-right cursor-pointer select-none hover:text-[#2D3E35] transition-colors"
                  title="Click to sort by Balance Due"
                >
                  <span className="inline-flex items-center justify-end w-full">
                    <span>Paid / Total ($)</span>
                    {renderSortIcon("balanceDue")}
                  </span>
                </th>
                <th className="py-2.5 px-3">Dietary &amp; Flight Notes</th>
                <th className="py-2.5 px-3 w-20 text-center">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#E5DDD0]/70">
              {filteredRows.length === 0 ? (
                <tr>
                  <td colSpan={8} className="py-12 text-center text-[#5C6B5E] bg-[#FAF8F5]">
                    <div className="max-w-xs mx-auto space-y-2">
                      <p className="font-semibold text-[#2D3E35] text-xs">No matching guests found</p>
                      <p className="text-[11px] text-[#5C6B5E]">
                        Your search or filter combination did not match any active guest records.
                      </p>
                      <button
                        type="button"
                        onClick={handleResetAllFilters}
                        className="mt-2 inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-white border border-[#E5DDD0] text-[#2D3E35] hover:bg-[#F2ECE4] transition-colors shadow-xs cursor-pointer"
                      >
                        <RotateCcw className="w-3.5 h-3.5 text-[#5C6B5E]" />
                        <span>Reset All Filters &amp; Search</span>
                      </button>
                    </div>
                  </td>
                </tr>
              ) : (
                filteredRows.map((row) => {
                  const statusConfig = STATUS_CONFIG[row.bookingStatus];
                  const initials = row.name
                    .split(" ")
                    .map((n) => n[0])
                    .join("")
                    .slice(0, 2)
                    .toUpperCase();

                  return (
                    <tr
                      key={row.id}
                      className="hover:bg-[#FAF8F5] transition-colors group"
                    >
                      {/* 0. Row Selection Checkbox */}
                      <td className="py-2.5 px-3 text-center">
                        <input
                          type="checkbox"
                          checked={selectedRowIds.has(row.id)}
                          onChange={() => handleToggleSelectRow(row.id)}
                          className="rounded border-[#E5DDD0] text-[#2D3E35] focus:ring-[#2D3E35] cursor-pointer"
                        />
                      </td>

                      {/* 1. Guest Name & Email */}
                      <td className="py-2 px-3">
                        <div className="flex items-center gap-2.5">
                          <button
                            type="button"
                            onClick={() => row.clientId && onInspectGuest?.(row.clientId)}
                            title="Open Guest Profile & Clearance"
                            className="w-7 h-7 rounded-full bg-[#2D3E35] text-amber-200 text-[10px] font-bold flex items-center justify-center shrink-0 cursor-pointer hover:ring-2 hover:ring-emerald-600 transition-all"
                          >
                            {initials || "G"}
                          </button>
                          <div className="min-w-0 flex-1">
                            <div className="flex items-center gap-1.5">
                              <button
                                type="button"
                                onClick={() => row.clientId && onInspectGuest?.(row.clientId)}
                                className="font-semibold text-[#2D3E35] hover:text-[#C07D63] hover:underline text-left text-xs truncate cursor-pointer flex-1 min-w-0"
                                title="Click to open full Guest Dossier"
                              >
                                {row.name}
                              </button>
                              <span
                                title={
                                  (row.missingItems || []).length > 0
                                    ? `Missing: ${(row.missingItems || []).join(", ")}`
                                    : "100% Pre-Departure Ready"
                                }
                                className={`text-[10px] font-mono font-semibold px-1.5 py-0.2 rounded-full shrink-0 ${
                                  (row.readinessScore ?? 0) >= 95
                                    ? "bg-emerald-50 text-emerald-700"
                                    : (row.readinessScore ?? 0) >= 60
                                    ? "bg-amber-50 text-amber-800"
                                    : "bg-rose-50 text-rose-700"
                                }`}
                              >
                                {row.readinessScore ?? 0}%
                              </span>
                            </div>
                            <div className="flex items-center gap-1.5">
                              <span className="text-[11px] text-[#5C6B5E] truncate px-1">
                                {row.email || "No email on file"}
                              </span>
                              {row.companionName && (
                                <span className="text-[10px] text-amber-900 bg-amber-50 px-1.5 rounded border border-amber-200 whitespace-nowrap shrink-0">
                                  + {row.companionName}
                                </span>
                              )}
                            </div>
                          </div>
                        </div>
                      </td>

                      {/* 2. Sanctuary */}
                      <td className="py-2.5 px-3">
                        <select
                          value={row.sanctuarySlug}
                          aria-label={`Retreat for ${row.name}`}
                          onChange={(e) => handleRetreatChange(row, e.target.value)}
                          className="w-full text-xs bg-transparent hover:bg-white focus:bg-white focus:outline-none px-1.5 py-1 rounded border border-transparent hover:border-[#E5DDD0] text-[#2D3E35] font-medium cursor-pointer"
                        >
                          {sanctuaryOptions.map((s) => (
                            <option
                              key={s.slug}
                              value={s.slug}
                              disabled={s.slug !== row.sanctuarySlug && !cohorts.some((c) => c.slug === s.slug)}
                            >
                              {s.flag} {s.name.split(",")[0]}
                            </option>
                          ))}
                        </select>
                      </td>

                      {/* 3. Suite / Room Tier */}
                      <td className="py-2.5 px-3">
                        <select
                          value={row.roomTier}
                          aria-label={`Room for ${row.name}`}
                          onChange={(e) => {
                            const roomTier = e.target.value;
                            void saveRow(row, { roomTier }, () =>
                              updateCrmTripItinerary(row.id, { room_tier: roomTier })
                            );
                          }}
                          className="w-full text-xs bg-transparent hover:bg-white focus:bg-white focus:outline-none px-1.5 py-1 rounded border border-transparent hover:border-[#E5DDD0] text-[#2D3E35] font-medium cursor-pointer"
                        >
                          {!ROOM_TIER_OPTIONS.includes(row.roomTier) && (
                            <option value={row.roomTier}>{row.roomTier || "Not chosen"}</option>
                          )}
                          {ROOM_TIER_OPTIONS.map((room) => (
                            <option key={room} value={room}>
                              {room}
                            </option>
                          ))}
                        </select>
                      </td>

                      {/* 4. Status */}
                      <td className="py-2 px-3">
                        <select
                          value={row.bookingStatus}
                          aria-label={`Status for ${row.name}`}
                          onChange={(e) => handleStatusChange(row, e.target.value as BookingStatus)}
                          className={`w-full py-1 px-2 rounded-md font-semibold text-center text-xs text-white cursor-pointer transition-colors border-0 ${statusConfig.bg}`}
                        >
                          {BOOKING_STATUSES.map((status) => (
                            <option key={status} value={status} className={`bg-white font-bold ${STATUS_CONFIG[status].option}`}>
                              {status}
                            </option>
                          ))}
                        </select>
                      </td>

                      {/* 5. Paid / Total ($) */}
                      <td className="py-2 px-3 text-right">
                        <div className="flex items-center justify-end gap-0.5">
                          <span className="text-[11px] text-[#5C6B5E]">$</span>
                          <EditableCell
                            type="number"
                            label={`Total paid by ${row.name}`}
                            value={String(row.amountPaid)}
                            onCommit={(value) => handlePaidCorrection(row, value)}
                            className="w-18 text-right font-semibold text-emerald-800 bg-transparent hover:bg-white focus:bg-white focus:outline-none px-1 py-0.5 rounded border border-transparent hover:border-[#E5DDD0]"
                          />
                        </div>
                        <div className="flex items-center justify-end gap-1.5 text-[10px]">
                          <span className="text-[#5C6B5E]">
                            / ${row.totalPrice.toLocaleString()}
                          </span>
                          {isInactiveRow(row) ? (
                            <span className="text-[#5C6B5E]">{row.bookingStatus}</span>
                          ) : row.balanceDue <= 0 ? (
                            <span className="text-emerald-700 font-semibold">Paid</span>
                          ) : (
                            <button
                              type="button"
                              onClick={() => openQuickPay(row)}
                              className="text-amber-800 hover:text-emerald-800 underline decoration-dotted font-semibold cursor-pointer"
                              title="Click to log a payment (persists to ledger)"
                            >
                              ${row.balanceDue.toLocaleString()} due
                            </button>
                          )}
                        </div>
                      </td>

                      {/* 6. Dietary & Flight Notes */}
                      <td className="py-2 px-3">
                        <EditableCell
                          label={`Dietary needs of ${row.name}`}
                          value={row.dietaryNotes}
                          placeholder={DIET_UNKNOWN}
                          onCommit={(value) => {
                            if (!row.clientId) return;
                            const clientId = row.clientId;
                            void saveRow(row, { dietaryNotes: value }, () =>
                              updateCrmClient(clientId, { dietary_requirements: value })
                            );
                          }}
                          className="w-full text-xs text-[#2D3E35] bg-transparent hover:bg-white focus:bg-white focus:outline-none px-1 py-0.5 rounded border border-transparent hover:border-[#E5DDD0]"
                        />
                        {row.healthNotes && (
                          <div className="text-[10px] text-amber-900 px-1 truncate" title={row.healthNotes}>
                            Health: {row.healthNotes}
                          </div>
                        )}
                        <div className="text-[10px] text-[#5C6B5E] px-1 truncate flex items-center gap-1">
                          <Plane className="w-3 h-3 text-[#5C6B5E] shrink-0" />
                          <span>{row.flightDetails || "No flight on file"}</span>
                        </div>
                      </td>

                      {/* 7. Actions */}
                      <td className="py-2 px-2 text-center">
                        <div className="flex items-center justify-center gap-1 opacity-75 group-hover:opacity-100 transition-opacity">
                          {row.clientId && onInspectGuest && (
                            <button
                              type="button"
                              onClick={() => onInspectGuest(row.clientId!)}
                              title="Open Guest Profile"
                              className="p-1.5 text-emerald-800 hover:bg-emerald-50 rounded transition-colors cursor-pointer"
                            >
                              <FileText className="w-3.5 h-3.5" />
                            </button>
                          )}
                          <button
                            type="button"
                            onClick={() => handlePrintDossier(row)}
                            title="Print Guest Dossier"
                            className="p-1.5 text-[#5C6B5E] hover:text-[#2D3E35] hover:bg-[#EBE3D8] rounded transition-colors cursor-pointer"
                          >
                            <Printer className="w-3.5 h-3.5" />
                          </button>
                          <button
                            type="button"
                            onClick={() => handleDeleteRow(row)}
                            title="Delete Booking"
                            className="p-1.5 text-[#5C6B5E] hover:text-rose-600 hover:bg-rose-50 rounded transition-colors cursor-pointer"
                          >
                            <Trash2 className="w-3.5 h-3.5" />
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
            {filteredRows.length > 0 && (
              <tfoot>
                <tr className="bg-[#FAF8F5] text-xs font-bold text-[#2D3E35] border-t border-[#E5DDD0]">
                  <td className="py-2.5 px-3" colSpan={5}>
                    Total ({totalAttendees} {totalAttendees === 1 ? "Guest" : "Guests"})
                  </td>
                  <td className="py-2.5 px-3 text-right">
                    <span className="text-emerald-800">
                      ${totalCollected.toLocaleString()} Paid
                    </span>{" "}
                    <span className="text-[#5C6B5E] font-normal">
                      / ${totalBilled.toLocaleString()}
                    </span>
                    {totalOutstanding > 0 && (
                      <div className="text-[10px] text-amber-800">
                        ${totalOutstanding.toLocaleString()} balance due
                      </div>
                    )}
                  </td>
                  <td colSpan={2} />
                </tr>
              </tfoot>
            )}
          </table>
        </div>
      </div>

      {/* 0-Hop Inline Log Payment Popover */}
      {quickPayRow && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-[#1F2C25]/45 backdrop-blur-xs"
          onClick={(e) => {
            if (e.target === e.currentTarget) setQuickPayRow(null);
          }}
        >
          <form
            onSubmit={handleSubmitQuickPay}
            className="w-full max-w-sm bg-[#FAF7F2] border border-[#E5DDD0] rounded-2xl shadow-2xl p-5 space-y-3.5 text-xs text-[#2D3E35]"
          >
            <div className="flex items-center justify-between border-b border-[#E5DDD0] pb-2.5">
              <div>
                <h3 className="font-serif text-base font-bold text-[#2D3E35]">
                  Log Payment — {quickPayRow.name}
                </h3>
                <p className="text-[11px] text-[#5C6B5E]">
                  Balance due: <strong className="text-[#C07D63]">${quickPayRow.balanceDue.toLocaleString()}</strong> of ${quickPayRow.totalPrice.toLocaleString()}
                </p>
              </div>
              <button
                type="button"
                onClick={() => setQuickPayRow(null)}
                className="p-1 text-[#5C6B5E] hover:text-[#2D3E35] cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div>
              <label className="block text-[11px] font-semibold text-[#5C6B5E] mb-1">
                Payment Amount (USD)
              </label>
              <input
                type="number"
                step="0.01"
                min="0.01"
                required
                value={quickPayAmount}
                onChange={(e) => setQuickPayAmount(e.target.value)}
                className="w-full px-3 py-2 rounded-lg bg-white border border-[#E5DDD0] text-sm font-mono font-semibold text-[#2D3E35] focus:outline-none focus:border-[#2D3E35]"
              />
            </div>

            <div>
              <label className="block text-[11px] font-semibold text-[#5C6B5E] mb-1">
                Payment Method
              </label>
              <select
                value={quickPayMethod}
                onChange={(e) => setQuickPayMethod(e.target.value)}
                className="w-full px-3 py-2 rounded-lg bg-white border border-[#E5DDD0] text-[#2D3E35]"
              >
                <option value="Card / VAX Payment">Card / VAX Payment</option>
                <option value="Bank Wire Transfer">Bank Wire Transfer</option>
                <option value="Zelle / Check">Zelle / Check</option>
              </select>
            </div>

            <div>
              <label className="block text-[11px] font-semibold text-[#5C6B5E] mb-1">
                Confirmation / Reference (optional)
              </label>
              <input
                type="text"
                value={quickPayRef}
                onChange={(e) => setQuickPayRef(e.target.value)}
                placeholder="e.g. VAX-12345 or Wire Ref"
                className="w-full px-3 py-2 rounded-lg bg-white border border-[#E5DDD0] text-[#2D3E35]"
              />
            </div>

            <div className="flex items-center justify-end gap-2 pt-2 border-t border-[#E5DDD0]">
              <button
                type="button"
                onClick={() => setQuickPayRow(null)}
                className="px-3 py-1.5 rounded-lg bg-[#F2ECE4] hover:bg-[#EBE3D8] text-[#2D3E35] font-medium cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={quickPayBusy}
                className="px-4 py-1.5 rounded-lg bg-[#2D3E35] hover:bg-[#1F2C25] text-[#FAF7F2] font-semibold cursor-pointer disabled:opacity-50"
              >
                {quickPayBusy ? "Saving…" : "Post Payment"}
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}

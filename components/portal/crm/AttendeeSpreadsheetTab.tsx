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
  Check,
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
  Eye,
  ShieldCheck,
  Compass,
} from "lucide-react";
import {
  CRMClientItem,
  CRMTripItem,
  CRMCohortItem,
  executeCopilotCrmAction,
  automateCrmTripOutreach,
  stageCohortChaserBatch,
  executeBulkTripAction,
  recordCrmTripSplitPayment,
} from "@/lib/sidecar-api";
import { printCohortManifest, printGuestClinicalDossier, printResortRoomingList } from "@/lib/print-export";
import { RETREATS } from "@/lib/retreats";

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
  checkOutDate: string;
  nights: number;
  roomTier: string;
  roomNumber: string;
  assignedHost: string;
  groupCategory: "confirmed" | "in_review" | "waitlist";
  bookingStatus:
  | "Confirmed"
  | "Deposit Paid"
  | "In Review"
  | "Waitlist"
  | "Completed"
  | "Cancelled"
  | "Medical Freeze";
  totalPrice: number;
  amountPaid: number;
  balanceDue: number;
  flightStatus: "Flight Booked & Chauffeur Set" | "Awaiting Flight Details" | "Airport Pickup Only" | "Self-Arranged";
  flightDetails: string;
  dietaryNotes: string;
  clinicalFlags?: string[];
  wellnessClearance?: "Confirmed" | "Awaiting Notes" | "Special Preference";
  waiverStatus?: "Pending" | "Signed" | "Exempt";
  medicalClearance?: "Cleared" | "Pending Review" | "Action Required";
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
    { slug: "puerto-vallarta-2027", name: "Puerto Vallarta, Mexico (Jan 28–31, 2027)", flag: "MX" },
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

const STATUS_CONFIG: Record<
  AttendeeRow["bookingStatus"],
  {
    label: string;
    dbStatus: string;
    bg: string;
    text: string;
    group: "confirmed" | "in_review" | "waitlist";
  }
> = {
  Confirmed: {
    label: "Confirmed",
    dbStatus: "CONFIRMED",
    bg: "bg-emerald-600 hover:bg-emerald-700",
    text: "text-white",
    group: "confirmed",
  },
  "Deposit Paid": {
    label: "Deposit Paid",
    dbStatus: "DEPOSIT_PAID",
    bg: "bg-amber-500 hover:bg-amber-600",
    text: "text-white",
    group: "in_review",
  },
  "In Review": {
    label: "In Review",
    dbStatus: "INQUIRY",
    bg: "bg-sky-600 hover:bg-sky-700",
    text: "text-white",
    group: "in_review",
  },
  Waitlist: {
    label: "Waitlist",
    dbStatus: "WAITLIST_PRIORITY",
    bg: "bg-purple-600 hover:bg-purple-700",
    text: "text-white",
    group: "waitlist",
  },
  Completed: {
    label: "Completed",
    dbStatus: "COMPLETED",
    bg: "bg-stone-500 hover:bg-stone-600",
    text: "text-white",
    group: "waitlist",
  },
  Cancelled: {
    label: "Cancelled",
    dbStatus: "CANCELLED",
    bg: "bg-rose-700 hover:bg-rose-800",
    text: "text-white",
    group: "waitlist",
  },
  "Medical Freeze": {
    label: "Medical Freeze",
    dbStatus: "MEDICAL_FREEZE",
    bg: "bg-indigo-700 hover:bg-indigo-800",
    text: "text-white",
    group: "waitlist",
  },
};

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

function normalizeWhatsAppPhone(rawPhone?: string): string {
  const digits = (rawPhone || "").replace(/\D/g, "");
  if (!digits) return "17135550148";
  if (digits.length === 10) return `1${digits}`;
  return digits;
}
function normalizeSanctuarySlug(raw?: string): string {
  const s = (raw || "").trim().toLowerCase();
  if (!s) return "puerto-vallarta-2027";
  if (s.includes("vallarta") || s.includes("pvr")) return "puerto-vallarta-2027";
  if (s.includes("riviera") || s.includes("tulum")) return "riviera-maya";
  return s;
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
    for (const s of SANCTUARY_OPTIONS) {
      map.set(s.slug, s);
    }
    for (const c of cohorts) {
      const slug = normalizeSanctuarySlug(c.slug);
      map.set(slug, {
        slug,
        name: `${c.destination || c.title} (${c.dates})`,
        flag: (c.country || "MX").slice(0, 2).toUpperCase(),
      });
    }
    for (const t of trips) {
      const slug = normalizeSanctuarySlug(t.sanctuary_slug);
      if (!map.has(slug)) {
        map.set(slug, {
          slug,
          name: slug.replace(/-/g, " ").replace(/\b\w/g, (ch) => ch.toUpperCase()),
          flag: "KAI",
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
  const [quickSanctuary, setQuickSanctuary] = useState("puerto-vallarta-2027");
  const [quickRoom, setQuickRoom] = useState("Oceanfront King Suite");
  const [quickStatus, setQuickStatus] = useState<AttendeeRow["bookingStatus"]>("Confirmed");
  const [quickPaid, setQuickPaid] = useState("2450");
  const [addingGuest, setAddingGuest] = useState(false);

  // Milestone Chaser & Bulk Broadcast State
  const [chaserMilestone, setChaserMilestone] = useState<"T-60" | "T-30" | "T-14" | "T-7">("T-30");
  const [stagingChaserBatch, setStagingChaserBatch] = useState(false);
  const [bulkHost, setBulkHost] = useState("Kareena Islam");
  const [showBulkBroadcast, setShowBulkBroadcast] = useState(false);
  const [bulkBroadcastMsg, setBulkBroadcastMsg] = useState("");
  const [bulkBusy, setBulkBusy] = useState(false);

  // 1-Click GUI Hospitality Quick Tools State
  const [copiedEmails, setCopiedEmails] = useState(false);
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
        quickPayRef.trim() || `PAY-${Date.now().toString().slice(-5)}`,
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

  const saveTimerRef = useRef<Record<string, NodeJS.Timeout>>({});

  const isInactiveRow = (r: AttendeeRow) =>
    r.bookingStatus === "Cancelled" || r.bookingStatus === "Medical Freeze";

  const pendingCount = useMemo(() => {
    return rows.filter((r) => r.bookingStatus === "In Review" || r.bookingStatus === "Deposit Paid").length;
  }, [rows]);

  const dietAlertCount = useMemo(() => {
    return rows.filter((r) => {
      if (isInactiveRow(r)) return false;
      const diet = (r.dietaryNotes || "").toLowerCase();
      return diet && !diet.includes("standard") && !diet.includes("none") && !diet.includes("no restrictions");
    }).length;
  }, [rows]);

  const balanceDueCount = useMemo(() => {
    return rows.filter((r) => !isInactiveRow(r) && r.balanceDue > 0).length;
  }, [rows]);

  const missingFlightCount = useMemo(() => {
    return rows.filter(
      (r) =>
        !isInactiveRow(r) &&
        (r.flightStatus === "Awaiting Flight Details" ||
          !r.flightDetails ||
          r.flightDetails.toLowerCase().includes("awaiting"))
    ).length;
  }, [rows]);

  const pendingClearanceCount = useMemo(() => {
    return rows.filter(
      (r) => !isInactiveRow(r) && (r.waiverStatus !== "Signed" || r.medicalClearance !== "Cleared")
    ).length;
  }, [rows]);

  const needsChaseRows = useMemo(() => {
    return rows.filter(
      (r) =>
        !isInactiveRow(r) &&
        (r.balanceDue > 0 ||
          r.flightStatus === "Awaiting Flight Details" ||
          !r.flightDetails ||
          r.flightDetails.toLowerCase().includes("awaiting") ||
          r.waiverStatus !== "Signed")
    );
  }, [rows]);

  const handleToggleSelectAll = () => {
    if (filteredRows.length > 0 && filteredRows.every((r) => selectedRowIds.has(r.id))) {
      setSelectedRowIds(new Set());
    } else {
      setSelectedRowIds(new Set(filteredRows.map((r) => r.id)));
    }
  };

  const handleToggleSelectRow = (id: string) => {
    setSelectedRowIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const handleBatchConfirmSelected = () => {
    if (selectedRowIds.size === 0) return;
    setSaveState("saving");
    setSaveMessage(`Confirming ${selectedRowIds.size} selected guest(s)...`);
    rows
      .filter((r) => selectedRowIds.has(r.id))
      .forEach((r) => handleUpdateRow(r.id, "bookingStatus", "Confirmed"));
    setSaveState("saved");
    setSaveMessage(`Confirmed ${selectedRowIds.size} selected guest reservations`);
  };

  const handleBatchDepositPaidSelected = () => {
    if (selectedRowIds.size === 0) return;
    setSaveState("saving");
    setSaveMessage(`Updating ${selectedRowIds.size} selected guest(s) to Deposit Paid...`);
    rows
      .filter((r) => selectedRowIds.has(r.id))
      .forEach((r) => handleUpdateRow(r.id, "bookingStatus", "Deposit Paid"));
    setSaveState("saved");
    setSaveMessage(`Marked ${selectedRowIds.size} selected guests as Deposit Paid`);
  };

  const handleBatchStageWelcomeEmails = async () => {
    if (selectedRowIds.size === 0) return;
    setSaveState("saving");
    setSaveMessage(`Staging welcome emails for ${selectedRowIds.size} guest(s)...`);
    const selectedTrips = rows.filter((r) => selectedRowIds.has(r.id) && r.tripId);
    let stagedCount = 0;
    for (const r of selectedTrips) {
      if (r.tripId) {
        try {
          await automateCrmTripOutreach(r.tripId, "draft_welcome", "Kareena Islam");
          stagedCount++;
        } catch (e) {
          console.error("Failed to stage welcome email for trip:", r.tripId, e);
        }
      }
    }
    setSaveState("saved");
    setSaveMessage(`Staged ${stagedCount} Welcome Letters in Action Review Queue`);
  };

  const handleExportSelectedCSV = () => {
    const targetRows = rows.filter((r) => selectedRowIds.has(r.id));
    if (targetRows.length === 0) return;
    const headers = [
      "Guest Name",
      "Email",
      "Sanctuary",
      "Room Tier",
      "Booking Status",
      "Total Price ($)",
      "Amount Paid ($)",
      "Balance Due ($)",
      "Flight Details",
      "Dietary & Health Notes",
    ];
    const csvRows = targetRows.map((r) => [
      r.name,
      r.email,
      r.sanctuaryName,
      r.roomTier,
      r.bookingStatus,
      r.totalPrice,
      r.amountPaid,
      r.balanceDue,
      r.flightDetails,
      r.dietaryNotes,
    ]);
    downloadCsvRows(
      `KAI_Selected_Guests_${new Date().toISOString().slice(0, 10)}.csv`,
      headers,
      csvRows
    );
  };

  const handleOneClickConfirmAllPending = () => {
    const pendingRows = rows.filter((r) => r.bookingStatus === "In Review" || r.bookingStatus === "Deposit Paid");
    if (pendingRows.length === 0) return;

    setSaveState("saving");
    setSaveMessage(`Confirming ${pendingRows.length} guest(s)...`);

    for (const r of pendingRows) {
      handleUpdateRow(r.id, "bookingStatus", "Confirmed");
    }

    setSaveState("saved");
    setSaveMessage(`Confirmed ${pendingRows.length} guest reservations in 1 click`);
  };

  const handleCopyEmails = () => {
    const list = filteredRows
      .map((r) => r.email)
      .filter(Boolean)
      .filter((e) => !e.includes("example.com") && !e.includes("guest@"));
    const textToCopy = (list.length > 0 ? list : filteredRows.map((r) => r.email)).join(", ");
    navigator.clipboard.writeText(textToCopy);
    setCopiedEmails(true);
    setTimeout(() => setCopiedEmails(false), 2400);
  };

  const handleAddDietaryTag = (rowId: string, currentNotes: string, tag: string) => {
    const cleanNotes = currentNotes ? currentNotes.trim() : "";
    const lower = cleanNotes.toLowerCase();
    const tagLower = tag.toLowerCase();

    let newNotes = "";
    if (lower.includes(tagLower)) {
      newNotes = cleanNotes
        .split(/[,;|]/)
        .map((s) => s.trim())
        .filter((s) => s.toLowerCase() !== tagLower)
        .join(", ");
    } else {
      newNotes = cleanNotes ? `${cleanNotes}, ${tag}` : tag;
    }
    handleUpdateRow(rowId, "dietaryNotes", newNotes);
  };

  // Always map live backend `trips` & `clients` so the board is 100% in sync with the database
  // Optimized O(N + M) index lookups (js-set-map-lookups)
  useEffect(() => {
    const clientByEmailMap = new Map<string, CRMClientItem>();
    const clientByNameMap = new Map<string, CRMClientItem>();
    for (const c of clients) {
      if (c.email) clientByEmailMap.set(c.email.toLowerCase().trim(), c);
      if (c.full_name) clientByNameMap.set(c.full_name.toLowerCase().trim(), c);
    }

    const mappedRows: AttendeeRow[] = trips.map((trip, idx) => {
      const emailKey = (trip.client_email || "").toLowerCase().trim();
      const nameKey = (trip.client_name || "").toLowerCase().trim();
      const matchedClient =
        (emailKey ? clientByEmailMap.get(emailKey) : null) ||
        (nameKey ? clientByNameMap.get(nameKey) : null);

      const stUpper = (trip.status || "").toUpperCase();
      let bookingStatus: AttendeeRow["bookingStatus"] = "Confirmed";
      let group: AttendeeRow["groupCategory"] = "confirmed";

      if (stUpper.includes("CANCEL")) {
        bookingStatus = "Cancelled";
        group = "waitlist";
      } else if (stUpper.includes("FREEZE")) {
        bookingStatus = "Medical Freeze";
        group = "waitlist";
      } else if (stUpper.includes("WAITLIST")) {
        bookingStatus = "Waitlist";
        group = "waitlist";
      } else if (stUpper.includes("DEPOSIT") || stUpper.includes("HOLD")) {
        bookingStatus = "Deposit Paid";
        group = "in_review";
      } else if (
        stUpper.includes("PROPOSAL") ||
        stUpper.includes("INQUIRY") ||
        stUpper.includes("REVIEW") ||
        stUpper.includes("PENDING")
      ) {
        bookingStatus = "In Review";
        group = "in_review";
      } else if (stUpper.includes("COMPLETE")) {
        bookingStatus = "Completed";
        group = "waitlist";
      }

      const total = Number(trip.total_investment ?? 0);
      const paid = Number(trip.paid_amount ?? 0);
      const balance =
        bookingStatus === "Cancelled" || bookingStatus === "Medical Freeze"
          ? 0
          : Math.max(0, Math.round((total - paid) * 100) / 100);

      const hasFlightData = Boolean(
        trip.smart_flight?.flight_number ||
        trip.smart_flight?.airline ||
        (trip.flight_details && !trip.flight_details.toLowerCase().includes("awaiting"))
      );
      const formattedFlight =
        trip.smart_flight?.airline || trip.smart_flight?.flight_number
          ? `${trip.smart_flight.airline || ""} ${trip.smart_flight.flight_number || ""}`.trim()
          : trip.flight_details || "Awaiting Flight Details";

      const normSlug = normalizeSanctuarySlug(trip.sanctuary_slug);
      const sanctuary =
        sanctuaryOptions.find((s) => s.slug === normSlug) ||
        sanctuaryOptions[0] || { slug: normSlug, name: normSlug, flag: "MX" };

      const computedWaiver =
        matchedClient?.waiver_status === "SIGNED"
          ? "Signed"
          : matchedClient?.waiver_status === "EXEMPT"
            ? "Exempt"
            : "Pending";
      const computedMed =
        matchedClient?.medical_clearance_status === "CLEARED"
          ? "Cleared"
          : matchedClient?.medical_clearance_status === "ACTION_REQUIRED"
            ? "Action Required"
            : "Pending Review";
      const dietStr =
        matchedClient?.dietary_requirements ||
        trip.dietary_notes ||
        matchedClient?.health_notes ||
        "No restrictions";

      const fallbackMissing: string[] = [];
      if (paid <= 0) fallbackMissing.push("Deposit Payment");
      if (balance > 0) fallbackMissing.push(`Balance ($${balance.toLocaleString()})`);
      if (!hasFlightData) fallbackMissing.push("Flight Itinerary");
      if (computedWaiver === "Pending") fallbackMissing.push("Liability Waiver");
      if (computedMed !== "Cleared") fallbackMissing.push("Medical Clearance");
      const fallbackScore =
        (paid > 0 ? 17 : 0) +
        (balance <= 0 ? 17 : 0) +
        (hasFlightData ? 17 : 0) +
        (computedWaiver !== "Pending" ? 17 : 0) +
        (computedMed === "Cleared" ? 16 : 0) +
        (dietStr && dietStr !== "No restrictions" ? 16 : 10);

      return {
        id: trip.id || `att_${idx + 1}`,
        clientId: matchedClient?.id || trip.client_id,
        tripId: trip.id,
        crmTripId: trip.crm_trip_id,
        name: trip.client_name || matchedClient?.full_name || "Sanctuary Guest",
        email: trip.client_email || matchedClient?.email || "guest@example.com",
        phone: trip.client_phone || matchedClient?.phone || "+1 (555) 019-2834",
        sanctuarySlug: sanctuary.slug,
        sanctuaryName: sanctuary.name,
        checkInDate: trip.dates || "TBD",
        checkOutDate: trip.dates || "TBD",
        nights: 3,
        roomTier: trip.room_tier || "Oceanfront King Suite",
        roomNumber: trip.assigned_room_number || `Suite ${idx + 1}`,
        assignedHost: trip.created_by || "Kareena Islam",
        groupCategory: group,
        bookingStatus,
        totalPrice: total,
        amountPaid: paid,
        balanceDue: balance,
        flightStatus: hasFlightData
          ? "Flight Booked & Chauffeur Set"
          : "Awaiting Flight Details",
        flightDetails: formattedFlight,
        dietaryNotes: dietStr,
        clinicalFlags: trip.clinical_flags || [],
        wellnessClearance: "Confirmed",
        waiverStatus: computedWaiver,
        medicalClearance: computedMed,
        companionName: matchedClient?.companion_name || undefined,
        readinessScore: typeof trip.readiness_score === "number" ? trip.readiness_score : fallbackScore,
        missingItems: Array.isArray(trip.missing_items) ? trip.missing_items : fallbackMissing,
      };
    });

    setRows(mappedRows);
  }, [clients, trips, sanctuaryOptions]);

  // Listen for Copilot lens filter commands
  useEffect(() => {
    const handleCrmCmd = (e: Event) => {
      const ce = e as CustomEvent<Record<string, any>>;
      const lens = ce.detail?.lens;
      if (lens === "ALL" || lens === "ALERTS" || lens === "BALANCE_DUE" || lens === "MISSING_FLIGHT") {
        setActiveLens(lens);
      }
    };
    window.addEventListener("kai:crm:command", handleCrmCmd);
    return () => window.removeEventListener("kai:crm:command", handleCrmCmd);
  }, []);

  // Persist row update to backend SQLite CRM database (debounced 450ms for typing)
  const syncRowToBackend = (updatedRow: AttendeeRow) => {
    if (saveTimerRef.current[updatedRow.id]) {
      clearTimeout(saveTimerRef.current[updatedRow.id]);
    }
    setSaveState("saving");
    saveTimerRef.current[updatedRow.id] = setTimeout(async () => {
      try {
        const statusCfg = STATUS_CONFIG[updatedRow.bookingStatus] || STATUS_CONFIG.Confirmed;
        await executeCopilotCrmAction({
          form_type: "crm_mutation",
          action_type: "update_crm_record",
          target_id: updatedRow.crmTripId || updatedRow.tripId,
          sanctuary_slug: updatedRow.sanctuarySlug,
          fields: {
            client_name: updatedRow.name,
            email: updatedRow.email,
            phone: updatedRow.phone,
            sanctuary_slug: updatedRow.sanctuarySlug,
            room_tier: updatedRow.roomTier,
            status: statusCfg.dbStatus,
            total_investment: updatedRow.totalPrice,
            amount_paid: updatedRow.amountPaid,
            dietary_requirements: updatedRow.dietaryNotes,
          },
        });
        setSaveState("saved");
        setSaveMessage(`Saved ${updatedRow.name}`);
      } catch (err) {
        console.error("Failed to sync row to CRM:", err);
        setSaveState("error");
      }
    }, 450);
  };

  // Update a single field on a row & auto-sync to backend CRM
  const handleUpdateRow = (rowId: string, field: keyof AttendeeRow, value: any) => {
    setRows((prev) =>
      prev.map((row) => {
        if (row.id !== rowId) return row;
        const updated: AttendeeRow = { ...row, [field]: value };

        if (field === "totalPrice" || field === "amountPaid") {
          const total = field === "totalPrice" ? Number(value) || 0 : row.totalPrice;
          const paid = field === "amountPaid" ? Number(value) || 0 : row.amountPaid;
          updated.balanceDue =
            updated.bookingStatus === "Cancelled" || updated.bookingStatus === "Medical Freeze"
              ? 0
              : Math.max(0, Math.round((total - paid) * 100) / 100);
        }

        if (field === "bookingStatus") {
          const conf = STATUS_CONFIG[value as AttendeeRow["bookingStatus"]];
          if (conf) {
            updated.groupCategory = conf.group;
          }
          updated.balanceDue =
            value === "Cancelled" || value === "Medical Freeze"
              ? 0
              : Math.max(0, Math.round((updated.totalPrice - updated.amountPaid) * 100) / 100);
        }

        if (field === "sanctuarySlug") {
          const found = SANCTUARY_OPTIONS.find((s) => s.slug === value);
          if (found) {
            updated.sanctuaryName = found.name;
          }
        }

        syncRowToBackend(updated);
        return updated;
      })
    );
  };

  // 1-Line K.I.S.S. Quick Add Guest Handler -> Directly writes to Backend CRM
  const handleQuickAddSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!quickName.trim() || addingGuest) return;

    setAddingGuest(true);
    setSaveState("saving");
    try {
      const cleanName = quickName.trim();
      const cleanEmail =
        quickEmail.trim() || `${cleanName.toLowerCase().replace(/[^a-z0-9]+/g, ".")}@example.com`;
      const statusCfg = STATUS_CONFIG[quickStatus] || STATUS_CONFIG.Confirmed;
      const paidVal = Number(quickPaid) || 0;

      await executeCopilotCrmAction({
        form_type: "crm_mutation",
        action_type: "create_crm_record",
        sanctuary_slug: quickSanctuary,
        fields: {
          client_name: cleanName,
          email: cleanEmail,
          sanctuary_slug: quickSanctuary,
          room_tier: quickRoom,
          status: statusCfg.dbStatus,
          total_investment: 14500,
          amount_paid: paidVal,
        },
      });

      setQuickName("");
      setQuickEmail("");
      setShowQuickAdd(false);
      setSaveState("saved");
      setSaveMessage(`Added ${cleanName} to CRM`);
      onRefreshData?.();
    } catch (err) {
      console.error("Failed to quick-add guest:", err);
      setSaveState("error");
    } finally {
      setAddingGuest(false);
    }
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

  // Duplicate row in Backend CRM
  const handleDuplicateRow = async (row: AttendeeRow) => {
    setSaveState("saving");
    try {
      const baseName = row.name.replace(/\s*\(Guest\s+\d+\)$/i, "").trim();
      const existingCopies = rows.filter((r) => r.name.startsWith(baseName)).length;
      const copyName = `${baseName} (Guest ${existingCopies + 1})`;
      const baseEmail = row.email.replace(/^guest\d+\./i, "");
      await executeCopilotCrmAction({
        form_type: "crm_mutation",
        action_type: "create_crm_record",
        sanctuary_slug: row.sanctuarySlug,
        fields: {
          client_name: copyName,
          email: `guest${existingCopies + 1}.${baseEmail}`,
          sanctuary_slug: row.sanctuarySlug,
          room_tier: row.roomTier,
          status: STATUS_CONFIG[row.bookingStatus]?.dbStatus || "CONFIRMED",
          total_investment: row.totalPrice,
          amount_paid: row.amountPaid,
          dietary_requirements: row.dietaryNotes,
        },
      });
      setSaveState("saved");
      setSaveMessage(`Duplicated ${row.name}`);
      onRefreshData?.();
    } catch (err) {
      console.error("Failed to duplicate row:", err);
      setSaveState("error");
    }
  };

  // Export to CSV
  const handleExportCSV = () => {
    const headers = [
      "Guest Name",
      "Email",
      "Sanctuary",
      "Room Tier",
      "Booking Status",
      "Total Price ($)",
      "Amount Paid ($)",
      "Balance Due ($)",
      "Flight Details",
      "Dietary & Health Notes",
    ];
    const csvRows = rows.map((r) => [
      r.name,
      r.email,
      r.sanctuaryName,
      r.roomTier,
      r.bookingStatus,
      r.totalPrice,
      r.amountPaid,
      r.balanceDue,
      r.flightDetails,
      r.dietaryNotes,
    ]);
    downloadCsvRows(
      `KAI_Sanctuary_Guests_${new Date().toISOString().slice(0, 10)}.csv`,
      headers,
      csvRows
    );
  };

  // Print Guest Dossier
  const handlePrintDossier = (row: AttendeeRow) => {
    printGuestClinicalDossier({
      client_name: row.name,
      sanctuary: row.sanctuaryName,
      room_tier: row.roomTier,
      overall_severity: row.wellnessClearance === "Confirmed" ? "LOW_CLEAR" : "MODERATE_HOLD",
      blocked_modalities: [],
      clinical_findings: [
        {
          category: "Dietary",
          rule: row.dietaryNotes,
          safe_alternative: "Organic chef-prepared low-inflammatory menu",
        },
        {
          category: "Aviation & Ground",
          rule: row.flightStatus,
          safe_alternative: row.flightDetails,
        },
      ],
      dietary_notes: row.dietaryNotes,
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
        (r.flightDetails && r.flightDetails.toLowerCase().includes(q)) ||
        (r.flightStatus && r.flightStatus.toLowerCase().includes(q)) ||
        r.bookingStatus.toLowerCase().includes(q);

      const matchesDest =
        destinationFilter === "ALL" || r.sanctuarySlug === destinationFilter;

      const matchesStatus =
        statusFilter === "ALL" || r.bookingStatus === statusFilter;

      let matchesLens = true;
      if (activeLens === "ALERTS") {
        const diet = (r.dietaryNotes || "").toLowerCase();
        matchesLens =
          !isInactiveRow(r) &&
          Boolean(
            diet &&
            !diet.includes("standard") &&
            !diet.includes("none") &&
            !diet.includes("no restrictions")
          );
      } else if (activeLens === "BALANCE_DUE") {
        matchesLens = !isInactiveRow(r) && r.balanceDue > 0;
      } else if (activeLens === "MISSING_FLIGHT") {
        matchesLens =
          !isInactiveRow(r) &&
          (r.flightStatus === "Awaiting Flight Details" ||
            !r.flightDetails ||
            r.flightDetails.toLowerCase().includes("awaiting"));
      } else if (activeLens === "PENDING_CLEARANCE") {
        matchesLens =
          !isInactiveRow(r) && (r.waiverStatus !== "Signed" || r.medicalClearance !== "Cleared");
      }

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

  const activeFilteredRows = filteredRows.filter((r) => !isInactiveRow(r));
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
                Email (Optional)
              </label>
              <input
                type="email"
                value={quickEmail}
                onChange={(e) => setQuickEmail(e.target.value)}
                placeholder="aria@example.com"
                className="w-full px-3 py-1.5 text-xs rounded-lg border border-[#E5DDD0] bg-[#FAF7F2] focus:bg-white focus:outline-none focus:ring-1 focus:ring-[#2D3E35]"
              />
            </div>

            <div>
              <label className="block text-[10px] font-semibold uppercase text-[#5C6B5E] mb-1">
                Sanctuary
              </label>
              <select
                value={quickSanctuary}
                onChange={(e) => setQuickSanctuary(e.target.value)}
                className="w-full px-2.5 py-1.5 text-xs rounded-lg border border-[#E5DDD0] bg-[#FAF7F2] text-[#2D3E35] focus:bg-white focus:outline-none cursor-pointer"
              >
                {sanctuaryOptions.map((s) => (
                  <option key={s.slug} value={s.slug}>
                    {s.flag} {s.name.split(",")[0]}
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
                  Status
                </label>
                <select
                  value={quickStatus}
                  onChange={(e) =>
                    setQuickStatus(e.target.value as AttendeeRow["bookingStatus"])
                  }
                  className="w-full px-2 py-1.5 text-xs rounded-lg border border-[#E5DDD0] bg-[#FAF7F2] text-[#2D3E35] focus:bg-white focus:outline-none cursor-pointer"
                >
                  <option value="Confirmed">Confirmed</option>
                  <option value="Deposit Paid">Deposit Paid</option>
                  <option value="In Review">In Review</option>
                  <option value="Waitlist">Waitlist</option>
                </select>
              </div>
              <div>
                <label className="block text-[10px] font-semibold uppercase text-[#5C6B5E] mb-1">
                  Paid ($)
                </label>
                <input
                  type="number"
                  value={quickPaid}
                  onChange={(e) => setQuickPaid(e.target.value)}
                  className="w-full px-2 py-1.5 text-xs rounded-lg border border-[#E5DDD0] bg-[#FAF7F2] text-[#2D3E35] focus:bg-white focus:outline-none"
                />
              </div>
            </div>

            <button
              type="submit"
              disabled={addingGuest || !quickName.trim()}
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
              <option value="Confirmed">Confirmed</option>
              <option value="Deposit Paid">Deposit Paid</option>
              <option value="In Review">In Review</option>
              <option value="Waitlist">Waitlist</option>
              <option value="Completed">Completed</option>
              <option value="Cancelled">Cancelled</option>
              <option value="Medical Freeze">Medical Freeze</option>
            </select>

            {saveState === "saving" && (
              <span className="text-[11px] text-amber-700 flex items-center gap-1">
                <RefreshCw className="w-3 h-3 animate-spin" /> Saving…
              </span>
            )}
            {saveState === "saved" && (
              <span className="text-[11px] text-emerald-700 flex items-center gap-1">
                <CheckCircle2 className="w-3 h-3" /> {saveMessage || "Saved"}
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
                    handleExportCSV();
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
                      ? filteredRows.filter((r) => selectedRowIds.has(r.id))
                      : filteredRows;
                    const matchedCohort = cohorts.find((c) => c.slug === destinationFilter);
                    printResortRoomingList({
                      resortName: matchedCohort?.resort_name || "Marival Armony Luxury Resort & Suites",
                      sanctuaryName:
                        matchedCohort?.title ||
                        (destinationFilter !== "ALL" ? destinationFilter : "KAI Wellness Retreats"),
                      dates: matchedCohort?.dates || "2026 – 2027 Season",
                      groupCode: "KAI-GTC-BLOCK",
                      rows: target.map((r) => ({
                        legalName: r.name,
                        email: r.email,
                        roomTier: r.roomTier,
                        roomNumber: r.roomNumber,
                        companionName: r.companionName,
                        checkIn: r.checkInDate,
                        flightDetails: r.flightDetails,
                        dietaryNotes: r.dietaryNotes,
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
                      capacity: filteredRows.length,
                      guests: filteredRows.map((r) => ({
                        guest_name: r.name,
                        room_tier: r.roomTier,
                        dietary_notes: r.dietaryNotes || "No restrictions",
                        // Allergies written in the health notes are not in dietaryNotes, so the backend's flags come first.
                        clinical_flags: [
                          ...(r.clinicalFlags || []).filter((flag) => !flag.startsWith("MEDICAL_")),
                          ...(r.dietaryNotes && !r.dietaryNotes.toLowerCase().includes("no restrictions") ? ["SPECIAL_DIET"] : []),
                        ],
                        flight: r.flightDetails,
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
                      capacity: filteredRows.length,
                      guests: filteredRows.map((r) => ({
                        guest_name: r.name,
                        room_tier: r.roomTier,
                        dietary_notes: r.dietaryNotes,
                        flight: r.flightDetails || "Awaiting Flight Details",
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
                  <span>{copiedEmails ? "Copied!" : "Copy Guest Emails"}</span>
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
              onClick={async () => {
                setShowAutoChasePanel((prev) => !prev);
                await executeCopilotCrmAction({
                  form_type: "auto_chase_missing",
                  action_type: "auto_chase_missing",
                  sanctuary_slug: destinationFilter === "ALL" ? "puerto-vallarta-2027" : destinationFilter,
                });
                setSaveState("saved");
                setSaveMessage("Audited missing items");
              }}
              className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-md text-[11px] font-semibold transition cursor-pointer border ${showAutoChasePanel
                ? "bg-[#2D3E35] text-[#FAF7F2] border-[#2D3E35]"
                : "bg-amber-50 hover:bg-amber-100 text-amber-900 border-amber-200"
                }`}
            >
              <Sparkles className="w-3 h-3 text-amber-600" />
              <span>Chase Missing ({needsChaseRows.length})</span>
            </button>
            {pendingCount > 0 && (
              <button
                type="button"
                onClick={handleOneClickConfirmAllPending}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md bg-emerald-700 hover:bg-emerald-800 text-white text-[11px] font-semibold transition cursor-pointer"
              >
                <Check className="w-3 h-3" />
                <span>Confirm ({pendingCount})</span>
              </button>
            )}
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
                    setStagingChaserBatch(true);
                    try {
                      const slug = destinationFilter === "ALL" ? "puerto-vallarta-2027" : destinationFilter;
                      const res = await stageCohortChaserBatch(slug, {
                        milestone: chaserMilestone,
                        trip_ids: selectedRowIds.size > 0
                          ? rows.filter((r) => selectedRowIds.has(r.id) && r.tripId).map((r) => r.tripId!)
                          : undefined,
                      });
                      setSaveState("saved");
                      setSaveMessage(
                        `Staged ${res.staged_count} ${chaserMilestone} chaser draft(s) in Action Review Queue (${res.skipped_ready_count} already 100% ready)`
                      );
                      if (typeof window !== "undefined") {
                        window.dispatchEvent(new Event("drafts-updated"));
                      }
                    } catch (err) {
                      setSaveState("error");
                      setSaveMessage(err instanceof Error ? err.message : "Failed to stage chasers");
                    } finally {
                      setStagingChaserBatch(false);
                    }
                  }}
                  className="px-2.5 py-1 rounded-md bg-[#2D3E35] hover:bg-[#1f2c25] disabled:opacity-50 text-white text-[11px] font-semibold cursor-pointer"
                >
                  {stagingChaserBatch ? "Staging..." : `Stage ${chaserMilestone} Chaser Drafts`}
                </button>
                <button
                  type="button"
                  onClick={async () => {
                    await executeCopilotCrmAction({
                      form_type: "batch_crm_update",
                      action_type: "batch_crm_update",
                      fields: { batch_operation: "mark all waivers signed" },
                    });
                    setSaveState("saved");
                    setSaveMessage("Marked all cohort waivers signed");
                    onRefreshData?.();
                  }}
                  className="px-2.5 py-1 rounded-md bg-emerald-700 hover:bg-emerald-800 text-white text-[11px] font-semibold cursor-pointer"
                >
                  Mark All Waivers Signed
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
                  if (r.balanceDue > 0) missingList.push(`$${r.balanceDue.toLocaleString()} balance`);
                  if (
                    r.flightStatus === "Awaiting Flight Details" ||
                    !r.flightDetails ||
                    r.flightDetails.toLowerCase().includes("awaiting")
                  ) {
                    missingList.push("flight #");
                  }
                  if (r.waiverStatus !== "Signed") missingList.push("waiver");
                  const cleanDigits = normalizeWhatsAppPhone(r.phone);
                  const checkInPath = `/my-retreat?ref=${encodeURIComponent(r.crmTripId || r.tripId || r.id)}`;
                  const checkInUrl =
                    typeof window !== "undefined" ? `${window.location.origin}${checkInPath}` : checkInPath;
                  const msgBody = encodeURIComponent(
                    `Hi ${r.name.split(" ")[0]}, warm greetings from KAI Sanctuary! Quick check-in for your ${r.sanctuaryName.split(",")[0]} stay (${r.roomTier}): could you confirm your ${missingList.join(" & ")} on your 60-second arrival pass here: ${checkInUrl} ? Thank you!`
                  );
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
                          title="Open Guest Self-Service Magic Check-In Pass"
                        >
                          Pass
                        </a>
                        <a
                          href={`https://wa.me/${cleanDigits}?text=${msgBody}`}
                          target="_blank"
                          rel="noreferrer"
                          className="px-2 py-1 rounded bg-emerald-50 hover:bg-emerald-100 text-emerald-900 border border-emerald-200 text-[10px] font-bold"
                        >
                          WhatsApp
                        </a>
                        <a
                          href={`mailto:${r.email}?subject=${encodeURIComponent(`KAI Sanctuary Quick Check-In: ${r.name}`)}&body=${msgBody}`}
                          className="px-2 py-1 rounded bg-[#FAF7F2] hover:bg-[#F2ECE4] text-[#2D3E35] border border-[#E5DDD0] text-[10px] font-semibold"
                        >
                          Email
                        </a>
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
                onClick={handleBatchConfirmSelected}
                className="px-2.5 py-1 bg-emerald-700 hover:bg-emerald-600 rounded-md font-semibold text-white transition-colors cursor-pointer"
              >
                Mark as Confirmed
              </button>
              <button
                type="button"
                onClick={handleBatchDepositPaidSelected}
                className="px-2.5 py-1 bg-white/10 hover:bg-white/20 rounded-md font-semibold text-white transition-colors cursor-pointer"
              >
                Mark as Deposit Paid
              </button>
              <button
                type="button"
                onClick={handleBatchStageWelcomeEmails}
                className="px-2.5 py-1 bg-white/10 hover:bg-white/20 rounded-md font-semibold text-white transition-colors cursor-pointer"
              >
                Stage Welcome Emails ({selectedRowIds.size})
              </button>
              <button
                type="button"
                onClick={handleExportSelectedCSV}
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
                    const tripIds = rows.filter((r) => selectedRowIds.has(r.id) && r.tripId).map((r) => r.tripId!);
                    if (!tripIds.length) return;
                    setBulkBusy(true);
                    try {
                      await executeBulkTripAction({ trip_ids: tripIds, action: "assign_host", value: bulkHost });
                      setSaveState("saved");
                      setSaveMessage(`Assigned ${bulkHost} to ${tripIds.length} guest(s)`);
                      onRefreshData?.();
                    } finally {
                      setBulkBusy(false);
                    }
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
                    const tripIds = rows.filter((r) => selectedRowIds.has(r.id) && r.tripId).map((r) => r.tripId!);
                    if (!tripIds.length || !bulkBroadcastMsg.trim()) return;
                    setBulkBusy(true);
                    try {
                      const res = await executeBulkTripAction({
                        trip_ids: tripIds,
                        action: "stage_broadcast",
                        message: bulkBroadcastMsg.trim(),
                      });
                      setSaveState("saved");
                      setSaveMessage(`Staged ${res.staged_draft_ids.length} group update draft(s) for review`);
                      setBulkBroadcastMsg("");
                      setShowBulkBroadcast(false);
                      if (typeof window !== "undefined") window.dispatchEvent(new Event("drafts-updated"));
                    } finally {
                      setBulkBusy(false);
                    }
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
                  const statusConfig =
                    STATUS_CONFIG[row.bookingStatus] || STATUS_CONFIG.Confirmed;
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
                              <input
                                type="text"
                                value={row.email}
                                onChange={(e) =>
                                  handleUpdateRow(row.id, "email", e.target.value)
                                }
                                className="w-full text-[11px] text-[#5C6B5E] bg-transparent hover:bg-white focus:bg-white focus:outline-none px-1 rounded border border-transparent hover:border-[#E5DDD0]"
                              />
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
                          onChange={(e) =>
                            handleUpdateRow(row.id, "sanctuarySlug", e.target.value)
                          }
                          className="w-full text-xs bg-transparent hover:bg-white focus:bg-white focus:outline-none px-1.5 py-1 rounded border border-transparent hover:border-[#E5DDD0] text-[#2D3E35] font-medium cursor-pointer"
                        >
                          {sanctuaryOptions.map((s) => (
                            <option key={s.slug} value={s.slug}>
                              {s.flag} {s.name.split(",")[0]}
                            </option>
                          ))}
                        </select>
                      </td>

                      {/* 3. Suite / Room Tier */}
                      <td className="py-2.5 px-3">
                        <select
                          value={row.roomTier}
                          onChange={(e) =>
                            handleUpdateRow(row.id, "roomTier", e.target.value)
                          }
                          className="w-full text-xs bg-transparent hover:bg-white focus:bg-white focus:outline-none px-1.5 py-1 rounded border border-transparent hover:border-[#E5DDD0] text-[#2D3E35] font-medium cursor-pointer"
                        >
                          {!ROOM_TIER_OPTIONS.includes(row.roomTier) && (
                            <option value={row.roomTier}>{row.roomTier}</option>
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
                          onChange={(e) =>
                            handleUpdateRow(
                              row.id,
                              "bookingStatus",
                              e.target.value
                            )
                          }
                          className={`w-full py-1 px-2 rounded-md font-semibold text-center text-xs cursor-pointer transition-colors border-0 ${statusConfig.bg} ${statusConfig.text}`}
                        >
                          <option value="Confirmed" className="bg-white text-emerald-800 font-bold">
                            Confirmed
                          </option>
                          <option value="Deposit Paid" className="bg-white text-amber-800 font-bold">
                            Deposit Paid
                          </option>
                          <option value="In Review" className="bg-white text-sky-800 font-bold">
                            In Review
                          </option>
                          <option value="Waitlist" className="bg-white text-purple-800 font-bold">
                            Waitlist
                          </option>
                          <option value="Completed" className="bg-white text-stone-800 font-bold">
                            Completed
                          </option>
                          <option value="Cancelled" className="bg-white text-rose-800 font-bold">
                            Cancelled
                          </option>
                          <option value="Medical Freeze" className="bg-white text-indigo-800 font-bold">
                            Medical Freeze
                          </option>
                        </select>
                      </td>

                      {/* 5. Paid / Total ($) */}
                      <td className="py-2 px-3 text-right">
                        <div className="flex items-center justify-end gap-0.5">
                          <span className="text-[11px] text-[#5C6B5E]">$</span>
                          <input
                            type="number"
                            value={row.amountPaid}
                            onChange={(e) =>
                              handleUpdateRow(
                                row.id,
                                "amountPaid",
                                Number(e.target.value)
                              )
                            }
                            className="w-18 text-right font-semibold text-emerald-800 bg-transparent hover:bg-white focus:bg-white focus:outline-none px-1 py-0.5 rounded border border-transparent hover:border-[#E5DDD0]"
                          />
                        </div>
                        <div className="flex items-center justify-end gap-1.5 text-[10px]">
                          <span className="text-[#5C6B5E]">
                            / ${row.totalPrice.toLocaleString()}
                          </span>
                          {row.balanceDue <= 0 ? (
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
                        <input
                          type="text"
                          value={row.dietaryNotes}
                          onChange={(e) =>
                            handleUpdateRow(row.id, "dietaryNotes", e.target.value)
                          }
                          placeholder="Dietary notes…"
                          className="w-full text-xs text-[#2D3E35] bg-transparent hover:bg-white focus:bg-white focus:outline-none px-1 py-0.5 rounded border border-transparent hover:border-[#E5DDD0]"
                        />
                        <div className="text-[10px] text-[#5C6B5E] px-1 truncate flex items-center gap-1">
                          <Plane className="w-3 h-3 text-[#5C6B5E] shrink-0" />
                          <span>{row.flightDetails}</span>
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

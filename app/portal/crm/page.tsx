"use client";

import React, { useState, useEffect, useCallback, useRef } from "react";
import {
  Users,
  Search,
  RefreshCw,
  CreditCard,
  AlertTriangle,
  CheckCircle2,
  Compass,
  Layers,
  ShieldCheck,
  UserPlus,
  Plus,
  FileSpreadsheet,
  ListTodo,
  X,
} from "lucide-react";
import {
  fetchCrmClients,
  fetchCrmTrips,
  fetchCrmClientDetail,
  fetchCrmTripDetail,
  automateCrmTripOutreach,
  fetchCrmCohorts,
  fetchDuplicateClients,
  fetchCrmAuditLog,
  CRMClientItem,
  CRMTripItem,
  CRMCohortItem,
  DuplicateClientPair,
  CRMAuditEventItem,
  CRMClientDetailResponse,
} from "@/lib/sidecar-api";

import AttendeeSpreadsheetTab from "@/components/portal/crm/AttendeeSpreadsheetTab";
import CohortCommandTab from "@/components/portal/crm/CohortCommandTab";
import BillingFolioTab from "@/components/portal/crm/BillingFolioTab";
import dynamic from "next/dynamic";
import { GuestDetailDrawer } from "@/components/portal/crm/GuestDetailDrawer";
import TodayTab from "@/components/portal/crm/TodayTab";
import DuplicateReviewPanel from "@/components/portal/crm/DuplicateReviewPanel";
import type { EditableTrip } from "@/components/portal/crm/TripBuilderModal";
import {
  careNotes,
  flightLabel,
  holdsPlace,
  isCancelledTrip,
  isQuotedTrip,
  passportLabel,
  passportNeedsAction,
  realEmail,
  sameSlug,
  usd,
} from "@/lib/crm-display";
import { CRM_COMMAND_EVENT, onFormFill, takePendingCrmCommand } from "@/lib/portal-form-bus";

const ClientFormModal = dynamic(() => import("@/components/portal/crm/ClientFormModal"), { ssr: false });
const TripBuilderModal = dynamic(() => import("@/components/portal/crm/TripBuilderModal"), { ssr: false });
const VaxReservationImporterModal = dynamic(() => import("@/components/portal/crm/VaxReservationImporterModal"), { ssr: false });

type CrmTab = "today" | "attendees" | "cohorts" | "billing";
type RosterLens = "ALL" | "ALERTS" | "BALANCE_DUE" | "MISSING_FLIGHT" | "PENDING_CLEARANCE";

const CRM_TABS: readonly string[] = ["today", "attendees", "cohorts", "billing"];
const ROSTER_LENSES: readonly string[] = ["ALL", "ALERTS", "BALANCE_DUE", "MISSING_FLIGHT", "PENDING_CLEARANCE"];

const failureText = (err: unknown, fallback: string) => (err instanceof Error && err.message ? err.message : fallback);

export default function NativeTravelCRMPage() {
  const [activeTab, setActiveTab] = useState<CrmTab>("today");
  const [guestViewMode, setGuestViewMode] = useState<"table" | "cards">("table");
  const [cohortFilterSlug, setCohortFilterSlug] = useState<string>("ALL");
  const [initialRosterSearch, setInitialRosterSearch] = useState<string>("");

  useEffect(() => {
    if (typeof window !== "undefined") {
      if (window.innerWidth < 768) {
        setGuestViewMode("cards");
      }
      const params = new URLSearchParams(window.location.search);
      const q = params.get("search");
      if (q) {
        setInitialRosterSearch(q);
        setActiveTab("attendees");
      }
      const openGuest = params.get("open_guest");
      if (openGuest) {
        handleOpenClientDetail(openGuest);
      }
    }
  }, []);
  const [clients, setClients] = useState<CRMClientItem[]>([]);
  const [trips, setTrips] = useState<CRMTripItem[]>([]);
  const [cohorts, setCohorts] = useState<CRMCohortItem[]>([]);
  // Counts finished loads, so views that fetch their own data know when to reload.
  const [dataRevision, setDataRevision] = useState(0);
  const [duplicatePairs, setDuplicatePairs] = useState<DuplicateClientPair[]>([]);
  const [auditEvents, setAuditEvents] = useState<CRMAuditEventItem[]>([]);
  const [showDuplicatesPanel, setShowDuplicatesPanel] = useState(false);
  const [showAuditPanel, setShowAuditPanel] = useState(false);
  const [loading, setLoading] = useState(true);
  const [searchQuery, setSearchQuery] = useState("");
  const [syncError, setSyncError] = useState<string | null>(null);

  // Keep a background/cached snapshot to avoid blanking UI during re-fetches
  const [isRefreshing, setIsRefreshing] = useState(false);
  const dataLoadedRef = useRef(false);
  const searchInputRef = useRef<HTMLInputElement>(null);

  // General CRM Modals
  const [clientModalOpen, setClientModalOpen] = useState(false);
  const [clientToEdit, setClientToEdit] = useState<CRMClientItem | null>(null);

  const [tripModalOpen, setTripModalOpen] = useState(false);
  const [tripToEdit, setTripToEdit] = useState<EditableTrip | null>(null);
  const [preselectedClientId, setPreselectedClientId] = useState<string | undefined>(undefined);
  const [vaxModalOpen, setVaxModalOpen] = useState(false);

  // Selected detail drawer
  const [selectedClientDetail, setSelectedClientDetail] = useState<CRMClientDetailResponse | null>(null);
  const [loadingClientDetail, setLoadingClientDetail] = useState(false);

  // Operational Lens State
  const [spreadsheetLens, setSpreadsheetLens] = useState<RosterLens>("ALL");

  // Automation state
  const [automatingTripId, setAutomatingTripId] = useState<string | null>(null);
  const [automationFeedback, setAutomationFeedback] = useState<string | null>(null);

  const loadData = useCallback(async (silent = false) => {
    if (!silent && !dataLoadedRef.current) {
      setLoading(true);
    } else {
      setIsRefreshing(true);
    }
    try {
      const [clientsData, tripsData, cohortsData] = await Promise.all([
        fetchCrmClients(),
        fetchCrmTrips(),
        fetchCrmCohorts(),
      ]);
      setClients(clientsData);
      setTrips(tripsData);
      setCohorts(cohortsData);
      setSyncError(null);
      dataLoadedRef.current = true;
    } catch (err) {
      console.error("Failed to load native CRM data:", err);
      setSyncError(err instanceof Error ? err.message : "Database connection error");
    } finally {
      setLoading(false);
      setIsRefreshing(false);
      setDataRevision((n) => n + 1);
    }
  }, []);

  useEffect(() => {
    loadData();
  }, [loadData]);

  // Compares guests across the whole CRM, so it runs on opening the page and after a merge, not on every refresh.
  const loadDuplicates = useCallback(async () => {
    const res = await fetchDuplicateClients().catch(() => null);
    if (res) setDuplicatePairs(res.pairs || []);
  }, []);

  useEffect(() => {
    fetchDuplicateClients()
      .then((res) => setDuplicatePairs(res.pairs || []))
      .catch(() => null);
  }, []);

  useEffect(() => {
    const handleCrmUpdated = () => {
      loadData(true);
    };
    window.addEventListener("crm-updated", handleCrmUpdated);
    const unsubFormFill = onFormFill((proposal) => {
      loadData(true);
      if (proposal.target_tab === "billing" || proposal.form_type === "billing_folio") {
        setActiveTab("billing");
      } else if (proposal.target_tab === "attendees" || proposal.form_type === "attendee_row") {
        setActiveTab("attendees");
        setGuestViewMode("table");
      } else if (proposal.target_tab === "cohorts" || proposal.form_type === "cohort_update") {
        setActiveTab("cohorts");
      } else if (proposal.target_tab === "clients" || proposal.form_type === "client_form") {
        setActiveTab("attendees");
        setGuestViewMode("cards");
        if (proposal.form_type === "client_form") {
          setClientToEdit(null);
          setClientModalOpen(true);
        }
      } else if (proposal.form_type === "trip_builder") {
        setActiveTab("attendees");
        setTripToEdit(null);
        setTripModalOpen(true);
      } else if (proposal.form_type === "crm_mutation") {
        setAutomationFeedback(proposal.summary || "CRM record updated by KAI Assistant.");
      }
    });
    return () => {
      window.removeEventListener("crm-updated", handleCrmUpdated);
      unsubFormFill();
    };
  }, [loadData]);

  // Listen to Universal Copilot UI Commands (tab switches, modal launches, filter lenses, guest drawers)
  useEffect(() => {
    const handleCrmCommand = (e: Event) => {
      const ce = e as CustomEvent<Record<string, any>>;
      const cmd = ce.detail || {};
      if (CRM_TABS.includes(cmd.crm_tab)) {
        setActiveTab(cmd.crm_tab as CrmTab);
      }
      if (cmd.view_mode === "table" || cmd.view_mode === "cards") {
        setGuestViewMode(cmd.view_mode);
      }
      if (ROSTER_LENSES.includes(cmd.lens)) {
        setActiveTab("attendees");
        setGuestViewMode("table");
        setSpreadsheetLens(cmd.lens as RosterLens);
      }
      if (cmd.open_modal === "vax") {
        setVaxModalOpen(true);
      } else if (cmd.open_modal === "new_guest") {
        setClientToEdit(null);
        setClientModalOpen(true);
      } else if (cmd.open_modal === "new_trip") {
        setTripToEdit(null);
        setTripModalOpen(true);
      } else if (cmd.open_modal === "new_cohort") {
        setActiveTab("cohorts");
      } else if (cmd.open_modal === "duplicates") {
        setShowDuplicatesPanel(true);
      } else if (cmd.open_modal === "audit_log") {
        setShowAuditPanel(true);
        fetchCrmAuditLog(60).then(setAuditEvents).catch(() => null);
      }
      if (cmd.open_guest_id && typeof cmd.open_guest_id === "string") {
        handleOpenClientDetail(cmd.open_guest_id);
      }
      if (cmd.title) {
        setAutomationFeedback(`KAI Assistant: ${cmd.title}`);
      }
    };
    window.addEventListener(CRM_COMMAND_EVENT, handleCrmCommand);
    // The roster listens too, so a command that came from another page waits until this page has mounted.
    const timer = setTimeout(() => {
      const pending = takePendingCrmCommand();
      if (pending) window.dispatchEvent(new CustomEvent(CRM_COMMAND_EVENT, { detail: pending }));
    }, 0);
    return () => {
      clearTimeout(timer);
      window.removeEventListener(CRM_COMMAND_EVENT, handleCrmCommand);
    };
  }, []);

  // A failure stays until it is dismissed: four seconds is easy to miss.
  useEffect(() => {
    if (automationFeedback && !automationFeedback.startsWith("Notice:")) {
      const timer = setTimeout(() => {
        setAutomationFeedback(null);
      }, 4000);
      return () => clearTimeout(timer);
    }
  }, [automationFeedback]);

  // Each modal closes itself on Escape. The guest drawer closes only when nothing is open on top of it.
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !vaxModalOpen && !clientModalOpen && !tripModalOpen) setSelectedClientDetail(null);
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [vaxModalOpen, clientModalOpen, tripModalOpen]);

  const handleOpenClientDetail = async (clientId: string) => {
    setLoadingClientDetail(true);
    try {
      const detail = await fetchCrmClientDetail(clientId);
      setSelectedClientDetail(detail);
    } catch (err) {
      setAutomationFeedback(`Notice: ${failureText(err, "Could not open this guest")}`);
    } finally {
      setLoadingClientDetail(false);
    }
  };

  /** Reloads the CRM and the open guest, so the drawer never shows what was there before a save. */
  const refreshAll = async () => {
    const openId = selectedClientDetail?.client.id;
    await loadData(true);
    if (!openId) return;
    const fresh = await fetchCrmClientDetail(openId).catch(() => null);
    // Staff may have closed the drawer or opened someone else while this loaded.
    if (fresh) setSelectedClientDetail((current) => (current?.client.id === openId ? fresh : current));
  };

  // The list rows carry no itinerary, so the editor always opens on the full booking.
  const handleOpenTripDetail = async (tripId: string) => {
    try {
      const detail = await fetchCrmTripDetail(tripId);
      setTripToEdit(detail.trip);
      setTripModalOpen(true);
    } catch (err) {
      setAutomationFeedback(`Notice: ${failureText(err, "Could not open this booking")}`);
    }
  };

  const handleInspectCompanion = async (companionName: string, companionId?: string) => {
    if (companionId) {
      await handleOpenClientDetail(companionId);
      return;
    }
    const cleanName = companionName.toLowerCase().trim();
    const matches = clients.filter((c) => c.full_name.trim().toLowerCase() === cleanName);
    const matched = matches.length === 1 ? matches[0] : undefined;
    if (matched) {
      await handleOpenClientDetail(matched.id);
    } else {
      setAutomationFeedback(
        matches.length > 1
          ? `Notice: ${matches.length} guests are called ${companionName}. Open the right one from the guest list.`
          : `Notice: ${companionName} has no guest record yet.`
      );
    }
  };

  const handleAutomate = async (
    tripId: string,
    actionType: "draft_welcome" | "draft_packing_guide" | "draft_flight_coordination" | "draft_post_retreat_arc",
    label: string
  ) => {
    setAutomatingTripId(tripId);
    setAutomationFeedback(null);
    try {
      const res = await automateCrmTripOutreach(tripId, actionType);
      setAutomationFeedback(
        `Automated "${label}" (Draft #${res.draft_id} staged in Action Review Queue for advisor approval).`
      );
      if (typeof window !== "undefined") {
        window.dispatchEvent(new Event("drafts-updated"));
      }
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : "Automation failed";
      setAutomationFeedback(`Notice: ${msg}`);
    } finally {
      setAutomatingTripId(null);
    }
  };

  const activeTrips = trips.filter((t) => holdsPlace(t.status));
  const collected = trips
    .filter((t) => !isCancelledTrip(t.status))
    .reduce((sum, t) => sum + Number(t.paid_amount || 0), 0);
  const missingFlightCount = activeTrips.filter((t) => !isQuotedTrip(t.status) && !flightLabel(t)).length;

  const searchTerm = searchQuery.trim().toLowerCase();
  const shownClients = searchTerm
    ? clients.filter((c) =>
        [c.full_name, realEmail(c.email), c.phone, c.companion_name, ...(c.tags || [])].some((field) =>
          (field || "").toLowerCase().includes(searchTerm)
        )
      )
    : clients;

  return (
    <div className="space-y-4">
      {/* Compact Header Strip */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <h1 className="font-serif text-2xl font-bold text-[#2D3E35] tracking-tight">
            Guests &amp; Bookings
          </h1>
          <span
            title={syncError || "Up to date"}
            className={`w-2 h-2 rounded-full ${syncError ? "bg-rose-500" : "bg-emerald-500"}`}
          />
          {syncError && (
            <span role="alert" className="text-[11px] font-medium text-rose-700">Could not load: {syncError}</span>
          )}
        </div>

        {/* Streamlined Primary Actions */}
        <div className="flex items-center gap-1.5 flex-wrap">
          {duplicatePairs.length > 0 && (
            <button
              type="button"
              onClick={() => setShowDuplicatesPanel((prev) => !prev)}
              className="inline-flex items-center gap-1.5 px-2.5 py-1.5 text-xs font-semibold bg-rose-50 hover:bg-rose-100 text-rose-900 border border-rose-300 rounded-lg transition-colors cursor-pointer"
              title="Merge duplicate guest profiles"
            >
              <Users className="w-3.5 h-3.5" />
              <span>{duplicatePairs.length} Duplicate{duplicatePairs.length === 1 ? "" : "s"}</span>
            </button>
          )}

          <button
            type="button"
            onClick={() => {
              setTripToEdit(null);
              setPreselectedClientId(undefined);
              setTripModalOpen(true);
            }}
            className="inline-flex items-center gap-1.5 px-3.5 py-1.5 text-xs font-semibold bg-[#2D3E35] text-[#FAF7F2] hover:bg-[#1f2c25] rounded-lg transition-colors cursor-pointer shadow-2xs"
          >
            <Plus className="w-3.5 h-3.5 text-[#D9967E]" />
            <span>New Booking</span>
          </button>

          <button
            type="button"
            onClick={() => setVaxModalOpen(true)}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-semibold bg-emerald-800 text-white hover:bg-emerald-900 rounded-lg transition-colors cursor-pointer"
            title="Paste a VAX or supplier confirmation"
          >
            <Compass className="w-3.5 h-3.5 text-emerald-300" />
            <span>Paste VAX</span>
          </button>

          <button
            type="button"
            onClick={() => {
              setClientToEdit(null);
              setClientModalOpen(true);
            }}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-semibold bg-white hover:bg-[#F2ECE4] text-[#2D3E35] border border-[#E5DDD0] rounded-lg transition-colors cursor-pointer"
          >
            <UserPlus className="w-3.5 h-3.5 text-[#5C6B5E]" />
            <span>New Guest</span>
          </button>

          <button
            type="button"
            onClick={async () => {
              const next = !showAuditPanel;
              setShowAuditPanel(next);
              if (next) {
                const logs = await fetchCrmAuditLog(40).catch(() => []);
                setAuditEvents(logs);
              }
            }}
            className={`p-1.5 rounded-lg border transition-colors cursor-pointer ${
              showAuditPanel
                ? "bg-[#2D3E35] text-white border-[#2D3E35]"
                : "text-[#5C6B5E] hover:text-[#2D3E35] bg-white hover:bg-[#F2ECE4] border-[#E5DDD0]"
            }`}
            title="Staff Activity History"
          >
            <ShieldCheck className="w-3.5 h-3.5" />
          </button>

          <button
            type="button"
            onClick={() => loadData(false)}
            disabled={loading || isRefreshing}
            className="p-1.5 text-[#5C6B5E] hover:text-[#2D3E35] bg-white hover:bg-[#F2ECE4] border border-[#E5DDD0] rounded-lg transition-colors cursor-pointer"
            title="Refresh"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading || isRefreshing ? "animate-spin" : ""}`} />
          </button>
        </div>
      </div>

      {/* 0-Hop Cohort Capacity Filter Pills (instant roster filtering without tab switching) */}
      {cohorts.length > 0 && activeTab === "attendees" && (
        <div className="flex items-center gap-1.5 overflow-x-auto pb-0.5 text-xs">
          <button
            type="button"
            onClick={() => setCohortFilterSlug("ALL")}
            className={`px-3 py-1 rounded-full border font-medium whitespace-nowrap transition-colors cursor-pointer ${
              cohortFilterSlug === "ALL"
                ? "bg-[#2D3E35] text-[#FAF7F2] border-[#2D3E35]"
                : "bg-white text-[#5C6B5E] border-[#E5DDD0] hover:bg-[#F2ECE4]"
            }`}
          >
            All Retreats ({trips.length})
          </button>
          {cohorts.map((c) => {
            const booked = activeTrips.filter((t) => sameSlug(t.sanctuary_slug, c.slug)).length;
            const open = Math.max(0, (c.capacity_limit || 14) - booked);
            const active = cohortFilterSlug === c.slug;
            return (
              <button
                key={c.slug}
                type="button"
                onClick={() => setCohortFilterSlug(active ? "ALL" : c.slug)}
                className={`inline-flex items-center gap-1.5 px-3 py-1 rounded-full border whitespace-nowrap transition-colors cursor-pointer ${
                  active
                    ? "bg-[#2D3E35] text-[#FAF7F2] border-[#2D3E35] font-semibold"
                    : "bg-white text-[#2D3E35] border-[#E5DDD0] hover:bg-[#F2ECE4]"
                }`}
              >
                <span>{c.destination || c.title.split(" ")[0]}</span>
                <span className={`text-[10px] font-mono ${active ? "text-[#FAF7F2]/80" : "text-[#5C6B5E]"}`}>
                  {booked}/{c.capacity_limit || 14}
                </span>
                <span
                  className={`text-[10px] px-1.5 rounded-full font-semibold ${
                    open === 0
                      ? "bg-rose-100 text-rose-800"
                      : active
                      ? "bg-[#FAF7F2]/20 text-[#FAF7F2]"
                      : "bg-emerald-50 text-emerald-800"
                  }`}
                >
                  {open === 0 ? "Full" : `${open} open`}
                </span>
              </button>
            );
          })}
        </div>
      )}

      {showDuplicatesPanel && (
        <DuplicateReviewPanel
          pairs={duplicatePairs}
          onClose={() => setShowDuplicatesPanel(false)}
          onInspectGuest={handleOpenClientDetail}
          onNotify={setAutomationFeedback}
          onMerged={(message) => {
            setAutomationFeedback(message);
            if (duplicatePairs.length === 1) setShowDuplicatesPanel(false);
            loadData(true);
            loadDuplicates();
          }}
        />
      )}

      {/* Staff Audit Trail Panel (Who Changed What & When) */}
      {showAuditPanel && (
        <div className="rounded-xl border border-[#E5DDD0] bg-white p-4 shadow-xs space-y-3 text-xs animate-in fade-in">
          <div className="flex items-center justify-between border-b border-[#E5DDD0] pb-2">
            <div className="font-serif font-bold text-sm text-[#2D3E35] flex items-center gap-1.5">
              <ShieldCheck className="w-4 h-4 text-emerald-700" />
              <span>Staff Audit Trail (Who Changed What &amp; When)</span>
            </div>
            <button
              type="button"
              onClick={() => setShowAuditPanel(false)}
              className="text-[#5C6B5E] hover:text-[#2D3E35] font-semibold cursor-pointer"
            >
              Close
            </button>
          </div>
          {auditEvents.length === 0 ? (
            <p className="text-[#5C6B5E]">No staff audit events recorded yet.</p>
          ) : (
            <div className="max-h-64 overflow-y-auto divide-y divide-[#E5DDD0]/60">
              {auditEvents.map((ev) => (
                <div key={ev.id} className="py-2 flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <span className="font-mono text-[10px] font-bold px-1.5 py-0.5 rounded bg-[#FAF7F2] border border-[#E5DDD0] text-[#2D3E35] mr-2">
                      {ev.action}
                    </span>
                    <span className="font-semibold text-[#2D3E35]">{ev.operator_email}</span>
                    <span className="text-[#5C6B5E] ml-1.5">
                      on {ev.entity_type} ({ev.entity_id.slice(0, 12)})
                    </span>
                  </div>
                  <span className="text-[10px] font-mono text-[#5C6B5E]">
                    {ev.created_at ? new Date(ev.created_at).toLocaleString() : ""}
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Unified Workspace Tabs + Compact Clickable Metrics Strip */}
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-2.5 bg-white px-3 py-2 rounded-xl border border-[#E5DDD0]">
        <div className="flex items-center gap-2 flex-wrap">
          <div className="flex bg-[#F2ECE4] rounded-lg p-0.5 text-xs border border-[#E5DDD0] gap-0.5">
            <button
              onClick={() => setActiveTab("today")}
              className={`px-3 py-1.5 rounded-md font-semibold transition-colors flex items-center gap-1.5 cursor-pointer ${
                activeTab === "today"
                  ? "bg-white text-[#2D3E35] shadow-xs"
                  : "text-[#5C6B5E] hover:text-[#2D3E35]"
              }`}
            >
              <ListTodo className="w-3.5 h-3.5 text-[#C07D63]" />
              <span>Today</span>
            </button>

            <button
              onClick={() => setActiveTab("attendees")}
              className={`px-3 py-1.5 rounded-md font-semibold transition-colors flex items-center gap-1.5 cursor-pointer ${
                activeTab === "attendees"
                  ? "bg-white text-[#2D3E35] shadow-xs"
                  : "text-[#5C6B5E] hover:text-[#2D3E35]"
              }`}
            >
              <FileSpreadsheet className="w-3.5 h-3.5 text-[#1A73E8]" />
              <span>Roster</span>
            </button>

            <button
              onClick={() => setActiveTab("cohorts")}
              className={`px-3 py-1.5 rounded-md font-semibold transition-colors flex items-center gap-1.5 cursor-pointer ${
                activeTab === "cohorts"
                  ? "bg-white text-[#2D3E35] shadow-xs"
                  : "text-[#5C6B5E] hover:text-[#2D3E35]"
              }`}
            >
              <Layers className="w-3.5 h-3.5 text-[#C07D63]" />
              <span>Cohorts</span>
            </button>

            <button
              onClick={() => setActiveTab("billing")}
              className={`px-3 py-1.5 rounded-md font-semibold transition-colors flex items-center gap-1.5 cursor-pointer ${
                activeTab === "billing"
                  ? "bg-white text-[#2D3E35] shadow-xs"
                  : "text-[#5C6B5E] hover:text-[#2D3E35]"
              }`}
            >
              <CreditCard className="w-3.5 h-3.5 text-emerald-700" />
              <span>Billing</span>
            </button>
          </div>

          {activeTab === "attendees" && (
            <div className="bg-[#FAF7F2] rounded-lg p-0.5 border border-[#E5DDD0] flex items-center text-[11px]">
              <button
                type="button"
                onClick={() => setGuestViewMode("table")}
                className={`px-2 py-1 rounded-md font-semibold transition-colors cursor-pointer ${
                  guestViewMode === "table"
                    ? "bg-white text-[#2D3E35] shadow-xs"
                    : "text-[#5C6B5E] hover:text-[#2D3E35]"
                }`}
              >
                Table
              </button>
              <button
                type="button"
                onClick={() => setGuestViewMode("cards")}
                className={`px-2 py-1 rounded-md font-semibold transition-colors cursor-pointer ${
                  guestViewMode === "cards"
                    ? "bg-white text-[#2D3E35] shadow-xs"
                    : "text-[#5C6B5E] hover:text-[#2D3E35]"
                }`}
              >
                Cards
              </button>
            </div>
          )}
        </div>

        {/* Single-Row Clickable Summary Metrics + Collapsible Tasks Toggle */}
        <div className="flex items-center gap-3 text-xs text-[#5C6B5E] flex-wrap">
          <button
            type="button"
            onClick={() => {
              setActiveTab("attendees");
              setGuestViewMode("cards");
            }}
            className="hover:text-[#2D3E35] transition-colors cursor-pointer"
          >
            <strong className="text-[#2D3E35]">{clients.length}</strong> guests
          </button>
          <span className="text-[#E5DDD0]">·</span>
          <button
            type="button"
            onClick={() => {
              setActiveTab("attendees");
              setGuestViewMode("table");
              setSpreadsheetLens("ALL");
            }}
            className="hover:text-[#2D3E35] transition-colors cursor-pointer"
          >
            <strong className="text-[#2D3E35]">{activeTrips.length}</strong> active bookings
          </button>
          <span className="text-[#E5DDD0]">·</span>
          <button
            type="button"
            onClick={() => {
              setActiveTab("attendees");
              setGuestViewMode("table");
              setSpreadsheetLens("BALANCE_DUE");
            }}
            className="hover:text-[#2D3E35] transition-colors cursor-pointer"
            title="Filter balances due"
          >
            <strong className="text-emerald-800">
              {usd(Math.round(collected))}
            </strong>{" "}
            collected
          </button>
          <span className="text-[#E5DDD0]">·</span>
          <button
            type="button"
            onClick={() => {
              setActiveTab("attendees");
              setGuestViewMode("table");
              setSpreadsheetLens("MISSING_FLIGHT");
            }}
            className="hover:text-[#2D3E35] transition-colors cursor-pointer"
            title="Filter missing flights"
          >
            <strong className="text-[#2D3E35]">{missingFlightCount}</strong> without a flight
          </button>
        </div>
      </div>

      {activeTab === "today" && (
        <TodayTab
          revision={dataRevision}
          clients={clients}
          trips={trips}
          onInspectGuest={handleOpenClientDetail}
          onInspectTrip={handleOpenTripDetail}
          onNotify={setAutomationFeedback}
        />
      )}

      {/* TAB: ATTENDEE & VACATION SPREADSHEET OR GUEST CARDS */}
      {(activeTab === "attendees" && guestViewMode === "table") && (
        <AttendeeSpreadsheetTab
          clients={clients}
          trips={trips}
          cohorts={cohorts}
          initialLens={spreadsheetLens}
          externalSanctuaryFilter={cohortFilterSlug}
          initialSearch={initialRosterSearch}
          onRefreshData={loadData}
          onInspectGuest={(clientId) => handleOpenClientDetail(clientId)}
          onInspectTrip={(tripId) => handleOpenTripDetail(tripId)}
        />
      )}

      {/* TAB 1: GROUP COHORTS & CRISIS AUTOMATIONS */}
      {activeTab === "cohorts" && (
        <CohortCommandTab
          trips={trips}
          cohorts={cohorts}
          onRefresh={loadData}
          onCohortsChanged={() => loadData(true)}
          onNotify={(msg) => setAutomationFeedback(msg)}
          clients={clients}
          onInspectGuest={(clientId) => handleOpenClientDetail(clientId)}
          onInspectTrip={(tripId) => handleOpenTripDetail(tripId)}
        />
      )}

      {/* TAB 3: SANCTUARY PAY, MULTI-CURRENCY FX & SPLIT FOLIOS */}
      {activeTab === "billing" && (
        <BillingFolioTab
          trips={trips}
          onRefresh={loadData}
          onNotify={(msg) => setAutomationFeedback(msg)}
          clients={clients}
          onInspectGuest={(clientId) => handleOpenClientDetail(clientId)}
          onInspectTrip={(tripId) => handleOpenTripDetail(tripId)}
        />
      )}

      {/* TAB: GUEST DIRECTORY CARDS */}
      {(activeTab === "attendees" && guestViewMode === "cards") && (
        <div className="space-y-3">
          <div className="flex items-center justify-between gap-2 bg-white px-3 py-2.5 rounded-xl border border-[#E5DDD0]">
            <div className="relative flex-1 max-w-xs">
              <Search className="w-3.5 h-3.5 text-[#5C6B5E] absolute left-3 top-2.5" />
              <input
                ref={searchInputRef}
                type="text"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Search name, email, phone or tag"
                aria-label="Search guests"
                className="w-full pl-9 pr-8 py-1.5 text-xs bg-[#FAF7F2] border border-[#E5DDD0] rounded-lg focus:bg-white focus:outline-none focus:ring-1 focus:ring-[#2D3E35]"
              />
              {searchQuery && (
                <button
                  type="button"
                  onClick={() => setSearchQuery("")}
                  className="absolute right-2.5 top-2.5 text-[#5C6B5E] hover:text-[#2D3E35] cursor-pointer"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              )}
            </div>
            <span className="text-xs text-[#5C6B5E]">
              {searchTerm ? `${shownClients.length} of ${clients.length}` : clients.length} guests
            </span>
          </div>

          {shownClients.length === 0 ? (
            <div className="text-center py-12 bg-white rounded-xl border border-[#E5DDD0]">
              <p className="font-serif text-base font-bold text-[#2D3E35]">No Guests Found</p>
              <p className="text-xs text-[#5C6B5E] mt-1">Add a guest or clear your search filter.</p>
            </div>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
              {shownClients.map((client) => (
                <div
                  key={client.id}
                  onClick={() => handleOpenClientDetail(client.id)}
                  className="p-4 rounded-xl bg-white border border-[#E5DDD0] hover:border-[#2D3E35]/40 transition-colors space-y-2.5 cursor-pointer"
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="font-serif font-bold text-sm text-[#2D3E35] truncate">
                        {client.full_name}
                      </div>
                      <div className="text-[11px] text-[#5C6B5E] truncate">
                        {realEmail(client.email) || "No email"}{client.phone ? `, ${client.phone}` : ""}
                      </div>
                    </div>
                    <span className="text-xs font-mono font-semibold text-emerald-800 shrink-0">
                      ${client.total_lifetime_spend.toLocaleString()}
                    </span>
                  </div>

                  {careNotes(client.dietary_requirements, client.health_notes) && (
                    <div className="text-[11px] text-amber-900 bg-amber-50/70 px-2.5 py-1.5 rounded-lg border border-amber-200/70 line-clamp-3">
                      {careNotes(client.dietary_requirements, client.health_notes)}
                    </div>
                  )}

                  <div className="pt-2 flex items-center justify-between border-t border-[#E5DDD0]/60 text-[11px] text-[#5C6B5E]">
                    <span>
                      {client.total_trips_count} trip{client.total_trips_count === 1 ? "" : "s"},{" "}
                      <span className={passportNeedsAction(client.passport_status) ? "text-rose-800" : ""}>
                        passport {passportLabel(client.passport_status).toLowerCase()}
                      </span>
                    </span>
                    <div className="flex items-center gap-2" onClick={(e) => e.stopPropagation()}>
                      <button
                        type="button"
                        onClick={() => {
                          setClientToEdit(client);
                          setClientModalOpen(true);
                        }}
                        className="text-[#5C6B5E] hover:text-[#2D3E35] font-medium cursor-pointer"
                      >
                        Edit
                      </button>
                      <button
                        type="button"
                        onClick={() => handleOpenClientDetail(client.id)}
                        disabled={loadingClientDetail}
                        className="font-semibold text-[#2D3E35] hover:text-emerald-800 cursor-pointer"
                      >
                        Open →
                      </button>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* 360-Degree Guest Dossier & Compliance Slide-Over Drawer */}
      {selectedClientDetail && (
        <GuestDetailDrawer
          detail={selectedClientDetail}
          onClose={() => setSelectedClientDetail(null)}
          onEditClient={(clientToEdit) => {
            setClientToEdit(clientToEdit);
            setClientModalOpen(true);
          }}
          onNewProposal={(clientId) => {
            setPreselectedClientId(clientId);
            setTripToEdit(null);
            setTripModalOpen(true);
          }}
          onAutomateTrip={(tripId, actionType, label) => handleAutomate(tripId, actionType as any, label)}
          automatingTripId={automatingTripId}
          onInspectCompanion={handleInspectCompanion}
          onRefreshData={refreshAll}
          onInspectTrip={(tripId) => handleOpenTripDetail(tripId)}
        />
      )}

      {/* Client Form Modal (Create & Edit) */}
      <ClientFormModal
        isOpen={clientModalOpen}
        onClose={() => setClientModalOpen(false)}
        onSuccess={(msg) => {
          setAutomationFeedback(msg);
          refreshAll();
        }}
        clientToEdit={clientToEdit}
      />

      {/* Trip Builder & Itinerary Editor Modal */}
      <TripBuilderModal
        isOpen={tripModalOpen}
        onClose={() => setTripModalOpen(false)}
        onSuccess={(msg) => {
          setAutomationFeedback(msg);
          refreshAll();
        }}
        clients={clients}
        cohorts={cohorts}
        tripToEdit={tripToEdit}
        preselectedClientId={preselectedClientId}
      />

      {/* VAX VacationAccess 1-Click Package Importer */}
      <VaxReservationImporterModal
        isOpen={vaxModalOpen}
        onClose={() => setVaxModalOpen(false)}
        onImported={(msg) => {
          setAutomationFeedback(msg);
          loadData(true);
        }}
      />

      {/* Floating Auto-Dismissing Toast Notification */}
      {automationFeedback && (
        <div className="fixed bottom-5 right-5 left-5 sm:left-auto sm:max-w-md z-50 bg-[#2D3E35] text-[#FAF7F2] px-4 py-3 rounded-xl shadow-xl border border-[#3E5246] text-xs flex items-center space-x-3 animate-in fade-in slide-in-from-bottom-2">
          {automationFeedback.startsWith("Notice:") ? (
            <AlertTriangle className="w-4 h-4 text-amber-300 shrink-0" />
          ) : (
            <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0" />
          )}
          <span role="status" className="font-medium">{automationFeedback.replace(/^Notice: /, "")}</span>
          <button
            type="button"
            onClick={() => setAutomationFeedback(null)}
            className="text-stone-400 hover:text-white ml-2 cursor-pointer p-0.5 rounded transition-colors"
            aria-label="Dismiss Notification"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}
    </div>
  );
}
